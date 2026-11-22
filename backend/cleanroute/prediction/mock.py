"""Mock prediction provider.

MOCK DATA. The field below is an analytic function chosen to have realistic
*structure* (diurnal peaks, a few hotspots that drift, a gradient, a region of
low confidence, a small no-data patch, uncertainty growing with lead time) so
routing and the UI can be developed before Core A's model exists. It is not a
measurement and not a forecast. Every response built from it carries
``is_mock: true``.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import numpy as np

from ..geo import INNER_HANOI
from .base import ForecastMeta, GridField, GridSpec, PredictionProvider, utcnow

LOCAL_OFFSET_H = 7  # Asia/Ho_Chi_Minh, no DST

HOTSPOTS = (  # lat, lon, amplitude ug/m3, sigma km
    (21.005, 105.840, 28.0, 1.3),
    (21.030, 105.790, 22.0, 1.1),
    (21.060, 105.850, 18.0, 1.5),
)


def mock_grid_spec(res_deg: float = 0.0025) -> GridSpec:
    b = INNER_HANOI
    margin = 0.01
    lat0, lon0 = b.south - margin + res_deg / 2, b.west - margin + res_deg / 2
    nrows = int(math.ceil((b.north - b.south + 2 * margin) / res_deg))
    ncols = int(math.ceil((b.east - b.west + 2 * margin) / res_deg))
    return GridSpec(lat0, lon0, res_deg, res_deg, nrows, ncols)


def mock_field(lat: np.ndarray, lon: np.ndarray, t: datetime, lead_h: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    h = (t.hour + t.minute / 60 + LOCAL_OFFSET_H) % 24
    diurnal = 12 * math.exp(-((h - 8) ** 2) / 6) + 16 * math.exp(-((h - 20) ** 2) / 9) - 6 * math.exp(-((h - 14) ** 2) / 10)
    drift_km = 0.4 * (t.timestamp() / 3600 % 24)  # hotspots drift east ~0.4 km/h
    kx = 111.32 * math.cos(math.radians(21.03))
    v = 34 + diurnal + 9 * (21.03 - lat) / 0.05 + 5 * (lon - 105.82) / 0.05
    for hl, ho, amp, sig in HOTSPOTS:
        dx = (lon - ho) * kx - (drift_km % 6 - 3)
        dy = (lat - hl) * 111.32
        v = v + amp * np.exp(-(dx ** 2 + dy ** 2) / (2 * sig ** 2))
    v = np.clip(v, 3, None)
    conf = np.full_like(v, 0.9)
    # sparse-sensor area in the north-west: low confidence
    conf = np.where((lat > 21.065) & (lon < 105.80), 0.35, conf)
    conf = conf * (1 - 0.04 * lead_h)
    unc = 4 + 1.6 * lead_h + 0.08 * v
    # small no-data patch outside the study area corner
    v = np.where((lat < 20.972) & (lon > 105.882), np.nan, v)
    return v.astype(np.float32), unc.astype(np.float32), conf.astype(np.float32)


class MockPredictionProvider(PredictionProvider):
    name = "mock"
    is_mock = True

    def __init__(self, release_every_min: int = 15, step_min: int = 30, horizon_h: int = 6,
                 res_deg: float = 0.0025, clock=utcnow):
        self.release_every_min = release_every_min
        self.step_min = step_min
        self.horizon_h = horizon_h
        self.spec = mock_grid_spec(res_deg)
        self.clock = clock
        rows = self.spec.lat0 + np.arange(self.spec.nrows) * self.spec.dlat
        cols = self.spec.lon0 + np.arange(self.spec.ncols) * self.spec.dlon
        self._lat, self._lon = np.meshgrid(rows, cols, indexing="ij")

    def _base_time(self) -> datetime:
        now = self.clock()
        m = (now.minute // self.release_every_min) * self.release_every_min
        return now.replace(minute=m, second=0, microsecond=0)

    def fetch_status(self) -> ForecastMeta:
        base = self._base_time()
        n = self.horizon_h * 60 // self.step_min + 1
        steps = [base + timedelta(minutes=self.step_min * k) for k in range(n)]
        return ForecastMeta(
            forecast_version=f"mock-{base:%Y%m%dT%H%M}Z",
            generated_at=base + timedelta(minutes=2) if base + timedelta(minutes=2) <= self.clock() else base,
            base_time=base,
            steps=steps,
            grid=self.spec,
            source="mock",
            is_mock=True,
            data_freshness={"latest_observation_at": base, "sensors_active": 11, "sensors_expected": 12},
            notes=["MOCK DATA: synthetic analytic field, not measurements or a model forecast"],
        )

    def fetch_grid(self, meta: ForecastMeta, valid_time: datetime) -> GridField:
        lead_h = (valid_time - meta.base_time).total_seconds() / 3600
        v, u, c = mock_field(self._lat, self._lon, valid_time, lead_h)
        return GridField(valid_time=valid_time, values=v, uncertainty=u, confidence=c)

    def predict_points(self, forecast_version, points):
        out = []
        base = self._base_time()
        for lat, lon, t in points:
            lead = (t - base).total_seconds() / 3600
            v, u, _ = mock_field(np.array([lat]), np.array([lon]), t, lead)
            out.append({"lat": lat, "lon": lon, "time": t, "pm25": float(v[0]), "uncertainty": float(u[0])})
        return out

    def sensors(self) -> list[dict]:
        pts = [(21.028, 105.852), (21.036, 105.834), (21.003, 105.842), (21.019, 105.809), (21.047, 105.801),
               (21.058, 105.835), (21.001, 105.818), (20.988, 105.861), (21.074, 105.823), (21.012, 105.785),
               (21.040, 105.870), (21.067, 105.785)]
        return [{"id": f"mock-{i:02d}", "lat": la, "lon": lo, "status": "offline" if i == 11 else "active",
                 "is_mock": True} for i, (la, lo) in enumerate(pts)]


class FixedClock:
    """Deterministic clock for tests."""

    def __init__(self, t: datetime):
        self.t = t.astimezone(timezone.utc)

    def __call__(self) -> datetime:
        return self.t

    def advance(self, **kw):
        self.t = self.t + timedelta(**kw)
