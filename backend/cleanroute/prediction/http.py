"""Adapter for Core A's Hybrid Prediction Service over HTTP.

Implements the contract in docs/integration_contract.md:

    GET  {base}/v1/status                                   -> forecast metadata
    GET  {base}/v1/grid?forecast_version=..&valid_time=..   -> one grid
    POST {base}/v1/predict                                  -> coordinate predictions
    GET  {base}/v1/sensors                                  -> sensor list (optional)

Swapping the mock for the real service is a configuration change only:
PREDICTION_PROVIDER=http and PREDICTION_BASE_URL=...
"""
from __future__ import annotations

import logging
import time
from datetime import datetime

import httpx
import numpy as np

from .base import (UNIT, ForecastMeta, GridField, GridSpec, PredictionError, PredictionProvider, iso,
                   parse_time)

log = logging.getLogger("cleanroute.prediction.http")


def _arr(x, shape) -> np.ndarray | None:
    if x is None:
        return None
    a = np.array([[np.nan if v is None else v for v in row] for row in x], dtype=np.float32)
    if a.shape != shape:
        raise PredictionError(f"grid shape {a.shape} != expected {shape}")
    return a


class HttpPredictionProvider(PredictionProvider):
    name = "core-a-http"

    def __init__(self, base_url: str, api_key: str | None = None, timeout_s: float = 10.0, retries: int = 2,
                 transport: httpx.BaseTransport | None = None):
        headers = {"Accept": "application/json"}
        if api_key:
            headers["X-API-Key"] = api_key
        self.retries = retries
        self.client = httpx.Client(base_url=base_url.rstrip("/"), headers=headers,
                                   timeout=httpx.Timeout(timeout_s, connect=min(5.0, timeout_s)), transport=transport)

    def _request(self, method: str, url: str, **kw) -> dict:
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                r = self.client.request(method, url, **kw)
                if r.status_code >= 500:
                    raise PredictionError(f"{method} {url} -> HTTP {r.status_code}")
                if r.status_code >= 400:  # client errors are not retried
                    raise PredictionError(f"{method} {url} -> HTTP {r.status_code}: {r.text[:200]}")
                return r.json()
            except (httpx.TimeoutException, httpx.TransportError, PredictionError, ValueError) as exc:
                last = exc
                if isinstance(exc, PredictionError) and "HTTP 4" in str(exc):
                    break
                if attempt < self.retries:
                    time.sleep(0.5 * 2 ** attempt)
        raise PredictionError(str(last))

    def fetch_status(self) -> ForecastMeta:
        d = self._request("GET", "/v1/status")
        try:
            fresh = dict(d.get("data_freshness") or {})
            if fresh.get("latest_observation_at"):
                fresh["latest_observation_at"] = parse_time(fresh["latest_observation_at"])
            return ForecastMeta(
                forecast_version=str(d["forecast_version"]),
                generated_at=parse_time(d["generated_at"]),
                base_time=parse_time(d.get("base_time") or d["generated_at"]),
                steps=sorted(parse_time(s) for s in d["steps"]),
                grid=GridSpec.from_dict(d["grid"]),
                unit=d.get("unit", UNIT),
                source=d.get("source", "core-a"),
                is_mock=bool(d.get("is_mock", False)),
                interpolation=d.get("interpolation", "unspecified"),
                data_freshness=fresh,
                status=d.get("status", "ok"),
                notes=list(d.get("notes") or []),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise PredictionError(f"invalid status payload: {exc}") from exc

    def fetch_grid(self, meta: ForecastMeta, valid_time: datetime) -> GridField:
        d = self._request("GET", "/v1/grid", params={"forecast_version": meta.forecast_version, "valid_time": iso(valid_time)})
        if d.get("forecast_version") != meta.forecast_version:
            raise PredictionError(f"grid version {d.get('forecast_version')} != requested {meta.forecast_version}")
        if d.get("unit", UNIT) != UNIT:
            raise PredictionError(f"unexpected unit {d.get('unit')}")
        shape = (meta.grid.nrows, meta.grid.ncols)
        return GridField(
            valid_time=parse_time(d["valid_time"]),
            values=_arr(d["values"], shape),
            uncertainty=_arr(d.get("uncertainty"), shape),
            confidence=_arr(d.get("confidence"), shape),
        )

    def predict_points(self, forecast_version, points):
        body = {"forecast_version": forecast_version,
                "points": [{"lat": la, "lon": lo, "time": iso(t)} for la, lo, t in points]}
        d = self._request("POST", "/v1/predict", json=body)
        if d.get("forecast_version") != forecast_version:
            raise PredictionError("coordinate predictions came from a different forecast version")
        return [{"lat": p["lat"], "lon": p["lon"], "time": parse_time(p["time"]), "pm25": p.get("pm25"),
                 "uncertainty": p.get("uncertainty")} for p in d["predictions"]]

    def sensors(self) -> list[dict]:
        try:
            return list(self._request("GET", "/v1/sensors").get("sensors", []))
        except PredictionError:
            return []
