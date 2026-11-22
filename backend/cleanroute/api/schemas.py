"""Request models. Coordinates: WGS84. Timestamps: ISO 8601 with timezone (UTC recommended)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

ModeName = Literal["motorcycle", "ebike", "bicycle", "walk"]
StrategyName = Literal["fastest", "cleanest", "balanced"]


class LatLon(BaseModel):
    lat: float = Field(..., ge=-90, le=90, examples=[21.0287])
    lon: float = Field(..., ge=-180, le=180, examples=[105.8522])


def _aware(v: datetime | None) -> datetime | None:
    if v is not None and v.tzinfo is None:
        raise ValueError("timestamp must include a timezone, e.g. 2026-10-20T10:00:00Z or +07:00")
    return v


class RouteRequest(BaseModel):
    origin: LatLon
    destination: LatLon
    mode: ModeName = "motorcycle"
    departure_time: datetime | None = Field(None, description="Default: now")
    strategies: list[StrategyName] = Field(default_factory=lambda: ["fastest", "cleanest", "balanced"])
    balance_weight: float | None = Field(None, ge=0, le=1, description="Weight on time for Balanced (1 = time only). Default: automatic compromise")
    max_time_penalty_pct: float | None = Field(None, ge=0, le=300, description="Upper bound on Balanced extra time vs Fastest")
    include_segments: bool = True
    forecast_version: str | None = Field(None, description="Pin a cached version; default latest")

    @field_validator("departure_time")
    @classmethod
    def _tz(cls, v):
        return _aware(v)


class DepartureRequest(BaseModel):
    origin: LatLon
    destination: LatLon
    mode: ModeName = "motorcycle"
    window_start: datetime | None = Field(None, description="Default: now")
    window_end: datetime | None = Field(None, description="Default: window_start + 3 h, capped at the forecast horizon")
    step_minutes: int = Field(30, ge=10, le=120)
    forecast_version: str | None = None

    @field_validator("window_start", "window_end")
    @classmethod
    def _tz(cls, v):
        return _aware(v)


class PointTime(BaseModel):
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    time: datetime

    @field_validator("time")
    @classmethod
    def _tz(cls, v):
        return _aware(v)


class PointQuery(BaseModel):
    """Either `points` (each with its own time) or `coordinates` + `timestamps`.

    Pairing rule for the second form: equal lengths -> i-th coordinate with
    i-th timestamp; a single timestamp -> applied to every coordinate.
    """
    points: list[PointTime] | None = None
    coordinates: list[LatLon] | None = None
    timestamps: list[datetime] | None = None
    forecast_version: str = "latest"

    @model_validator(mode="after")
    def _pairing(self):
        if self.points:
            return self
        if not self.coordinates or not self.timestamps:
            raise ValueError("give either points[] or coordinates[] + timestamps[]")
        for t in self.timestamps:
            _aware(t)
        if len(self.timestamps) not in (1, len(self.coordinates)):
            raise ValueError("timestamps must have length 1 or the same length as coordinates")
        return self

    def pairs(self) -> list[tuple[float, float, datetime]]:
        if self.points:
            return [(p.lat, p.lon, p.time) for p in self.points]
        ts = self.timestamps if len(self.timestamps) == len(self.coordinates) else self.timestamps * len(self.coordinates)
        return [(c.lat, c.lon, t) for c, t in zip(self.coordinates, ts)]
