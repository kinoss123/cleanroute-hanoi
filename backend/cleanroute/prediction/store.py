"""Forecast version management, validation, caching and freshness.

One ActiveForecast object = one forecast version, fully loaded and immutable.
A request takes a reference to one ActiveForecast at the start and uses it for
everything it returns, so routes and heatmaps in one response can never mix
versions. A new version is validated and prepared off to the side, then
swapped in atomically; the previous version stays available for a while so
clients that pinned it (heatmap slider, departure comparison) keep working.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

from ..graph.model import RoadGraph
from .base import UNIT, ForecastBundle, ForecastMeta, PredictionError, PredictionProvider, iso, utcnow
from .grid import bilinear, time_weights

log = logging.getLogger("cleanroute.prediction.store")


@dataclass
class FreshnessPolicy:
    stale_after_min: float = 60.0      # forecast older than this -> warning
    expired_after_min: float = 180.0   # older than this -> pollution recommendations disabled
    observation_stale_min: float = 90.0
    min_sensor_share: float = 0.6
    min_confidence: float = 0.5        # cells below this are "low confidence"
    horizon_h: float = 6.0


class ForecastValidationError(PredictionError):
    pass


@dataclass
class ActiveForecast:
    meta: ForecastMeta
    bundle: ForecastBundle
    step_epochs: list[float]
    edge_pm: np.ndarray        # (S, E) float32
    edge_unc: np.ndarray       # (S, E) float32
    edge_conf: np.ndarray      # (S, E) float32
    edge_nodata: np.ndarray    # (S, E) bool
    loaded_at: datetime
    pm_min: float
    _lists: list[list[float]] = field(default_factory=list, repr=False)
    _cache: dict = field(default_factory=dict, repr=False)

    @property
    def version(self) -> str:
        return self.meta.forecast_version

    def pm_lists(self) -> list[list[float]]:
        if not self._lists:
            self._lists = [row.astype(np.float64).tolist() for row in self.edge_pm]
        return self._lists

    def pm_matrix(self) -> np.ndarray:
        m = self._cache.get("pm64")
        if m is None:
            m = self._cache["pm64"] = np.ascontiguousarray(self.edge_pm, dtype=np.float64)
        return m

    def steps_array(self) -> np.ndarray:
        a = self._cache.get("steps")
        if a is None:
            a = self._cache["steps"] = np.asarray(self.step_epochs, dtype=np.float64)
        return a

    def edge_pm_at(self, e: int, t: float) -> float:
        k0, k1, w1, _ = time_weights(self.step_epochs, t)
        lists = self.pm_lists()
        if w1 == 0.0:
            return lists[k0][e]
        return (1 - w1) * lists[k0][e] + w1 * lists[k1][e]

    def pm_function(self):
        """Fast closure pm(e, t_epoch) used inside the search loop."""
        lists = self.pm_lists()
        steps = self.step_epochs
        n = len(steps)
        if n == 1:
            row = lists[0]
            return lambda e, t: row[e]
        t0 = steps[0]
        dt = steps[1] - steps[0]
        uniform = all(abs((steps[i + 1] - steps[i]) - dt) < 1e-6 for i in range(n - 1))
        last = n - 1
        if uniform:
            def pm(e, t):
                x = (t - t0) / dt
                if x <= 0:
                    return lists[0][e]
                if x >= last:
                    return lists[last][e]
                k = int(x)
                w = x - k
                return (1 - w) * lists[k][e] + w * lists[k + 1][e]
            return pm
        return self.edge_pm_at

    def edge_attrs_at(self, e: int, t: float) -> tuple[float, float, float, bool, bool]:
        """(pm, uncertainty, confidence, nodata, beyond_horizon) at time t."""
        k0, k1, w1, beyond = time_weights(self.step_epochs, t)
        pm = (1 - w1) * self.edge_pm[k0, e] + w1 * self.edge_pm[k1, e]
        unc = (1 - w1) * self.edge_unc[k0, e] + w1 * self.edge_unc[k1, e]
        conf = min(self.edge_conf[k0, e], self.edge_conf[k1, e])
        nod = bool(self.edge_nodata[k0, e] or self.edge_nodata[k1, e])
        return float(pm), float(unc), float(conf), nod, beyond

    def nearest_step(self, t: datetime) -> int:
        te = t.timestamp()
        return int(np.argmin([abs(s - te) for s in self.step_epochs]))

    def points(self, lats, lons, times: list[datetime]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Coordinate-based prediction from the cached grids (same rule as Core A)."""
        lats = np.asarray(lats, dtype=np.float64)
        lons = np.asarray(lons, dtype=np.float64)
        pm = np.full(len(lats), np.nan)
        unc = np.full(len(lats), np.nan)
        beyond = np.zeros(len(lats), dtype=bool)
        epochs = np.array([t.timestamp() for t in times])
        for k0, k1, w1, bey, idx in _group_by_weights(self.step_epochs, epochs):
            f0, f1 = self.bundle.fields[k0], self.bundle.fields[k1]
            spec = self.meta.grid
            v = (1 - w1) * bilinear(spec, f0.values, lats[idx], lons[idx]) + w1 * bilinear(spec, f1.values, lats[idx], lons[idx])
            pm[idx] = v
            if f0.uncertainty is not None and f1.uncertainty is not None:
                unc[idx] = (1 - w1) * bilinear(spec, f0.uncertainty, lats[idx], lons[idx]) + w1 * bilinear(spec, f1.uncertainty, lats[idx], lons[idx])
            beyond[idx] = bey
        return pm, unc, beyond


def _group_by_weights(step_epochs, epochs):
    groups: dict[tuple, list[int]] = {}
    for i, t in enumerate(epochs):
        k0, k1, w1, bey = time_weights(step_epochs, float(t))
        groups.setdefault((k0, k1, round(w1, 6), bey), []).append(i)
    for (k0, k1, w1, bey), idx in groups.items():
        yield k0, k1, w1, bey, np.array(idx)


def validate_bundle(bundle: ForecastBundle, now: datetime, policy: FreshnessPolicy) -> list[str]:
    """Raise ForecastValidationError on hard failures; return soft warnings."""
    m = bundle.meta
    warnings: list[str] = []
    if not m.forecast_version:
        raise ForecastValidationError("empty forecast_version")
    if m.unit != UNIT:
        raise ForecastValidationError(f"unit {m.unit!r} != {UNIT!r}")
    if not m.steps:
        raise ForecastValidationError("no forecast steps")
    if any(b <= a for a, b in zip(m.steps, m.steps[1:])):
        raise ForecastValidationError("forecast steps are not strictly increasing")
    if m.generated_at > now + timedelta(minutes=5):
        raise ForecastValidationError(f"generated_at {iso(m.generated_at)} is in the future")
    if (m.steps[-1] - m.base_time) > timedelta(hours=policy.horizon_h, minutes=1):
        warnings.append("forecast extends beyond the agreed 6 h horizon; later steps are ignored by the UI")
    if len(bundle.fields) != len(m.steps):
        raise ForecastValidationError(f"{len(bundle.fields)} grids for {len(m.steps)} steps")
    shape = (m.grid.nrows, m.grid.ncols)
    for f, t in zip(bundle.fields, m.steps):
        if f.values.shape != shape:
            raise ForecastValidationError(f"grid at {iso(t)} has shape {f.values.shape}, expected {shape}")
        if abs((f.valid_time - t).total_seconds()) > 1:
            raise ForecastValidationError(f"grid valid_time {iso(f.valid_time)} does not match step {iso(t)}")
        finite = np.isfinite(f.values)
        share = finite.mean()
        if share < 0.5:
            raise ForecastValidationError(f"grid at {iso(t)} has only {share:.0%} finite cells")
        vals = f.values[finite]
        if vals.min() < 0 or vals.max() > 1000:
            raise ForecastValidationError(f"grid at {iso(t)} has PM2.5 outside 0..1000 ug/m3")
        if share < 0.95:
            warnings.append(f"{1 - share:.0%} of cells have no prediction at {iso(t)}")
    if m.interpolation and m.interpolation not in ("unspecified",) and "bilinear" not in m.interpolation:
        warnings.append(f"provider interpolation rule {m.interpolation!r} differs from ours; coordinate values may differ slightly")
    return warnings


def prepare(bundle: ForecastBundle, graph: RoadGraph | None, now: datetime) -> ActiveForecast:
    m = bundle.meta
    S = len(m.steps)
    E = graph.n_edges if graph is not None else 0
    pm = np.zeros((S, E), dtype=np.float32)
    unc = np.zeros((S, E), dtype=np.float32)
    conf = np.ones((S, E), dtype=np.float32)
    nod = np.zeros((S, E), dtype=bool)
    if graph is not None and E:
        lat = graph.edge_samp_lat.reshape(-1)
        lon = graph.edge_samp_lon.reshape(-1)
        for k, f in enumerate(bundle.fields):
            samples = bilinear(m.grid, f.values, lat, lon).reshape(E, 3)
            with np.errstate(all="ignore"):
                v = np.nanmean(samples, axis=1)
            missing = np.isnan(v)
            fill = float(np.nanmedian(f.values))
            v[missing] = fill
            pm[k] = v
            nod[k] = missing
            if f.uncertainty is not None:
                u = bilinear(m.grid, f.uncertainty, lat, lon).reshape(E, 3)
                with np.errstate(all="ignore"):
                    uu = np.nanmean(u, axis=1)
                uu[np.isnan(uu)] = float(np.nanmax(f.uncertainty))
                unc[k] = uu
            if f.confidence is not None:
                c = bilinear(m.grid, f.confidence, lat, lon).reshape(E, 3)
                with np.errstate(all="ignore"):
                    cc = np.nanmin(c, axis=1)
                cc[np.isnan(cc)] = 0.0
                conf[k] = cc
            conf[k][missing] = 0.0
    pm_min = float(pm.min()) if E else 0.0
    return ActiveForecast(meta=m, bundle=bundle, step_epochs=[t.timestamp() for t in m.steps], edge_pm=pm,
                          edge_unc=unc, edge_conf=conf, edge_nodata=nod, loaded_at=now, pm_min=max(0.0, pm_min))


@dataclass
class Freshness:
    level: str            # fresh | stale | expired | unavailable
    age_min: float | None
    pollution_enabled: bool
    warnings: list[dict]

    def to_dict(self) -> dict:
        return {"level": self.level, "age_min": None if self.age_min is None else round(self.age_min, 1),
                "pollution_recommendations_enabled": self.pollution_enabled, "warnings": self.warnings}


class ForecastStore:
    def __init__(self, provider: PredictionProvider, graph: RoadGraph | None, policy: FreshnessPolicy | None = None,
                 keep_versions: int = 3, clock=utcnow):
        self.provider = provider
        self.graph = graph
        self.policy = policy or FreshnessPolicy()
        self.keep_versions = keep_versions
        self.clock = clock
        self._versions: "OrderedDict[str, ActiveForecast]" = OrderedDict()
        self._active: ActiveForecast | None = None
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self.last_refresh_at: datetime | None = None
        self.last_success_at: datetime | None = None
        self.last_error: str | None = None
        self.last_warnings: list[str] = []
        self.refresh_count = 0
        self.refresh_failures = 0

    # -------------------------------------------------------------- access
    def snapshot(self) -> ActiveForecast | None:
        return self._active

    def get(self, version: str | None) -> ActiveForecast | None:
        if version in (None, "", "latest"):
            return self._active
        return self._versions.get(version)

    def versions(self) -> list[str]:
        return list(self._versions.keys())

    # ------------------------------------------------------------- refresh
    def refresh(self, force: bool = False) -> dict:
        """Poll the provider; load and swap in a new version if there is one."""
        if not self._refresh_lock.acquire(blocking=False):
            return {"status": "busy"}
        try:
            now = self.clock()
            self.last_refresh_at = now
            self.refresh_count += 1
            t0 = time.perf_counter()
            try:
                meta = self.provider.fetch_status()
            except Exception as exc:  # noqa: BLE001
                return self._fail(f"status request failed: {exc}")
            if not force and self._active is not None and meta.forecast_version == self._active.version:
                self.last_success_at = now
                self.last_error = None
                return {"status": "unchanged", "forecast_version": meta.forecast_version}
            if meta.forecast_version in self._versions and not force:
                # provider rolled back to a version we already hold
                with self._lock:
                    self._active = self._versions[meta.forecast_version]
                return {"status": "reactivated", "forecast_version": meta.forecast_version}
            try:
                bundle = self.provider.fetch_bundle(meta)
                warnings = validate_bundle(bundle, now, self.policy)
                active = prepare(bundle, self.graph, now)
            except Exception as exc:  # noqa: BLE001
                return self._fail(f"forecast {meta.forecast_version} rejected: {exc}")
            with self._lock:
                self._versions[active.version] = active
                self._versions.move_to_end(active.version)
                while len(self._versions) > self.keep_versions:
                    self._versions.popitem(last=False)
                self._active = active
            self.last_success_at = now
            self.last_error = None
            self.last_warnings = warnings
            ms = (time.perf_counter() - t0) * 1000
            log.info("forecast %s active (%d steps, %.0f ms)", active.version, len(meta.steps), ms)
            return {"status": "updated", "forecast_version": active.version, "warnings": warnings, "load_ms": round(ms)}
        finally:
            self._refresh_lock.release()

    def _fail(self, msg: str) -> dict:
        self.refresh_failures += 1
        self.last_error = msg
        log.warning(msg)
        return {"status": "error", "error": msg,
                "forecast_version": self._active.version if self._active else None}

    # ----------------------------------------------------------- freshness
    def freshness(self, fc: ActiveForecast | None = None, now: datetime | None = None) -> Freshness:
        fc = fc or self._active
        now = now or self.clock()
        p = self.policy
        if fc is None:
            return Freshness("unavailable", None, False, [{"code": "PREDICTION_UNAVAILABLE",
                             "message": "No PM2.5 forecast is loaded; only the fastest route can be computed."}])
        warnings: list[dict] = []
        age = (now - fc.meta.generated_at).total_seconds() / 60
        if age > p.expired_after_min:
            level, enabled = "expired", False
            warnings.append({"code": "PREDICTION_EXPIRED", "message":
                             f"The PM2.5 forecast is {age:.0f} min old. Pollution-based recommendations are disabled."})
        elif age > p.stale_after_min:
            level, enabled = "stale", True
            warnings.append({"code": "PREDICTION_STALE", "message":
                             f"The PM2.5 forecast is {age:.0f} min old; treat exposure estimates with extra caution."})
        else:
            level, enabled = "fresh", True
        if fc.step_epochs[-1] < now.timestamp():
            level, enabled = "expired", False
            warnings.append({"code": "PREDICTION_EXPIRED", "message": "All forecast steps are in the past."})
        fr = fc.meta.data_freshness or {}
        obs = fr.get("latest_observation_at")
        if isinstance(obs, datetime):
            obs_age = (now - obs).total_seconds() / 60
            if obs_age > p.observation_stale_min:
                warnings.append({"code": "SENSOR_DATA_STALE", "message":
                                 f"Latest sensor observation used by the forecast is {obs_age:.0f} min old."})
        active, expected = fr.get("sensors_active"), fr.get("sensors_expected")
        if active is not None and expected:
            if active / expected < p.min_sensor_share:
                warnings.append({"code": "SENSORS_MISSING", "message":
                                 f"Only {active} of {expected} sensors reported data."})
            elif active < expected:
                warnings.append({"code": "SENSORS_PARTIAL", "level": "info", "message":
                                 f"{expected - active} of {expected} sensors did not report in the last cycle."})
        if fc.meta.is_mock:
            warnings.append({"code": "MOCK_DATA", "level": "info", "message":
                             "Pollution values are MOCK data for development, not measurements or forecasts."})
        if fc.meta.status not in ("ok", "", None):
            warnings.append({"code": "PROVIDER_STATUS", "message": f"Prediction service reports status '{fc.meta.status}'."})
        return Freshness(level, age, enabled, warnings)

    def status(self) -> dict:
        fc = self._active
        fr = self.freshness(fc)
        d = {
            "provider": self.provider.name,
            "forecast_version": fc.version if fc else None,
            "generated_at": iso(fc.meta.generated_at) if fc else None,
            "base_time": iso(fc.meta.base_time) if fc else None,
            "steps": [iso(t) for t in fc.meta.steps] if fc else [],
            "source": fc.meta.source if fc else None,
            "is_mock": fc.meta.is_mock if fc else self.provider.is_mock,
            "unit": UNIT,
            "interpolation": fc.meta.interpolation if fc else None,
            "grid": fc.meta.grid.to_dict() if fc else None,
            "data_freshness": _jsonable(fc.meta.data_freshness) if fc else {},
            "freshness": fr.to_dict(),
            "versions_cached": self.versions(),
            "last_refresh_at": iso(self.last_refresh_at),
            "last_success_at": iso(self.last_success_at),
            "last_error": self.last_error,
            "validation_warnings": self.last_warnings,
            "notes": fc.meta.notes if fc else [],
        }
        return d


def _jsonable(d: dict) -> dict:
    out = {}
    for k, v in d.items():
        if isinstance(v, datetime):
            out[k] = iso(v)
        elif isinstance(v, float) and math.isnan(v):
            out[k] = None
        else:
            out[k] = v
    return out
