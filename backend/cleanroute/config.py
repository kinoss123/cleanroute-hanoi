"""Runtime configuration from environment variables (12-factor style).

Secrets (PREDICTION_API_KEY) are read from the environment or from a file
given by PREDICTION_API_KEY_FILE (Docker/Kubernetes secrets). They are never
logged or returned by the API.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .prediction.base import PredictionProvider
from .prediction.store import FreshnessPolicy


def _env(name: str, default: str | None = None) -> str | None:
    v = os.environ.get(name)
    return default if v is None or v == "" else v


def _secret(name: str) -> str | None:
    path = _env(name + "_FILE")
    if path and Path(path).exists():
        return Path(path).read_text(encoding="utf-8").strip()
    return _env(name)


@dataclass
class Settings:
    graph_path: str = "data/graph.npz"
    prediction_provider: str = "mock"           # mock | http
    prediction_base_url: str | None = None
    prediction_api_key: str | None = field(default=None, repr=False)
    prediction_timeout_s: float = 10.0
    refresh_interval_s: float = 300.0
    point_query_mode: str = "grid"             # grid | remote
    stale_after_min: float = 60.0
    expired_after_min: float = 180.0
    observation_stale_min: float = 90.0
    min_sensor_share: float = 0.6
    min_confidence: float = 0.5
    low_conf_route_share: float = 0.3
    max_snap_m: float = 400.0
    max_time_penalty_pct: float = 30.0
    route_cache_size: int = 512
    max_query_points: int = 5000
    cors_origins: list[str] = field(default_factory=lambda: ["*"])
    log_level: str = "INFO"
    log_json: bool = True

    @classmethod
    def from_env(cls) -> "Settings":
        f = lambda n, d: float(_env(n, str(d)))  # noqa: E731
        return cls(
            graph_path=_env("GRAPH_PATH", "data/graph.npz"),
            prediction_provider=_env("PREDICTION_PROVIDER", "mock").lower(),
            prediction_base_url=_env("PREDICTION_BASE_URL"),
            prediction_api_key=_secret("PREDICTION_API_KEY"),
            prediction_timeout_s=f("PREDICTION_TIMEOUT_S", 10),
            refresh_interval_s=f("REFRESH_INTERVAL_S", 300),
            point_query_mode=_env("POINT_QUERY_MODE", "grid").lower(),
            stale_after_min=f("STALE_AFTER_MIN", 60),
            expired_after_min=f("EXPIRED_AFTER_MIN", 180),
            observation_stale_min=f("OBSERVATION_STALE_MIN", 90),
            min_sensor_share=f("MIN_SENSOR_SHARE", 0.6),
            min_confidence=f("MIN_CONFIDENCE", 0.5),
            low_conf_route_share=f("LOW_CONF_ROUTE_SHARE", 0.3),
            max_snap_m=f("MAX_SNAP_M", 400),
            max_time_penalty_pct=f("MAX_TIME_PENALTY_PCT", 30),
            route_cache_size=int(f("ROUTE_CACHE_SIZE", 512)),
            max_query_points=int(f("MAX_QUERY_POINTS", 5000)),
            cors_origins=[o.strip() for o in _env("CORS_ORIGINS", "*").split(",") if o.strip()],
            log_level=_env("LOG_LEVEL", "INFO").upper(),
            log_json=_env("LOG_JSON", "1") not in ("0", "false", "no"),
        )

    def freshness_policy(self) -> FreshnessPolicy:
        return FreshnessPolicy(self.stale_after_min, self.expired_after_min, self.observation_stale_min,
                               self.min_sensor_share, self.min_confidence)


def make_provider(s: Settings) -> PredictionProvider:
    if s.prediction_provider == "mock":
        from .prediction.mock import MockPredictionProvider
        return MockPredictionProvider()
    if s.prediction_provider == "http":
        if not s.prediction_base_url:
            raise ValueError("PREDICTION_PROVIDER=http requires PREDICTION_BASE_URL")
        from .prediction.http import HttpPredictionProvider
        return HttpPredictionProvider(s.prediction_base_url, s.prediction_api_key, s.prediction_timeout_s)
    raise ValueError(f"unknown PREDICTION_PROVIDER {s.prediction_provider!r}")
