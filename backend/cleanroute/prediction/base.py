"""Hybrid Prediction Interface types shared by every provider (mock or Core A)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np

UNIT = "ug/m3"
INTERPOLATION_RULE = "bilinear-on-cell-centres/linear-in-time"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_time(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        v = value.strip()
        if v.endswith("Z"):
            v = v[:-1] + "+00:00"
        dt = datetime.fromisoformat(v)
    if dt.tzinfo is None:
        raise ValueError(f"timestamp without timezone: {value!r} (use UTC, e.g. 2026-10-20T10:00:00Z)")
    return dt.astimezone(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class GridSpec:
    """Regular lat/lon grid. (lat0, lon0) is the centre of cell [row 0, col 0] (south-west)."""
    lat0: float
    lon0: float
    dlat: float
    dlon: float
    nrows: int
    ncols: int

    @property
    def bounds(self) -> list[float]:
        """[south, west, north, east] of the outer cell edges."""
        return [self.lat0 - self.dlat / 2, self.lon0 - self.dlon / 2,
                self.lat0 + (self.nrows - 0.5) * self.dlat, self.lon0 + (self.ncols - 0.5) * self.dlon]

    def to_dict(self) -> dict:
        return {"lat0": self.lat0, "lon0": self.lon0, "dlat": self.dlat, "dlon": self.dlon,
                "nrows": self.nrows, "ncols": self.ncols, "bounds": self.bounds}

    @classmethod
    def from_dict(cls, d: dict) -> "GridSpec":
        return cls(float(d["lat0"]), float(d["lon0"]), float(d["dlat"]), float(d["dlon"]), int(d["nrows"]), int(d["ncols"]))


@dataclass
class GridField:
    valid_time: datetime
    values: np.ndarray                    # (nrows, ncols) PM2.5 in ug/m3, NaN = no prediction
    uncertainty: np.ndarray | None = None  # (nrows, ncols) 1-sigma, ug/m3
    confidence: np.ndarray | None = None   # (nrows, ncols) 0..1, provider-defined reliability


@dataclass
class ForecastMeta:
    forecast_version: str
    generated_at: datetime
    base_time: datetime
    steps: list[datetime]
    grid: GridSpec
    unit: str = UNIT
    source: str = "unknown"
    is_mock: bool = False
    interpolation: str = INTERPOLATION_RULE
    data_freshness: dict = field(default_factory=dict)  # latest_observation_at, sensors_active, sensors_expected
    status: str = "ok"
    notes: list[str] = field(default_factory=list)


@dataclass
class ForecastBundle:
    meta: ForecastMeta
    fields: list[GridField]


class PredictionError(RuntimeError):
    """Provider unreachable, timed out or returned invalid data."""


class PredictionProvider(ABC):
    name: str = "provider"
    is_mock: bool = False

    @abstractmethod
    def fetch_status(self) -> ForecastMeta:
        """Metadata of the newest available forecast version."""

    @abstractmethod
    def fetch_grid(self, meta: ForecastMeta, valid_time: datetime) -> GridField:
        """One forecast grid of a given version at one of meta.steps."""

    def fetch_bundle(self, meta: ForecastMeta) -> ForecastBundle:
        return ForecastBundle(meta, [self.fetch_grid(meta, t) for t in meta.steps])

    def predict_points(self, forecast_version: str, points: list[tuple[float, float, datetime]]) -> list[dict]:
        """Coordinate-based prediction from the provider itself (optional)."""
        raise NotImplementedError

    def sensors(self) -> list[dict]:
        return []
