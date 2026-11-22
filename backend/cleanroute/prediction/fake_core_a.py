"""Reference implementation of the Core A <-> Core B HTTP contract, backed by MOCK data.

Purpose:
  * integration tests of HttpPredictionProvider without Core A's model;
  * an executable example of the contract for Core A (payload shapes, version
    pinning, error codes);
  * fault injection (timeouts, 5xx, wrong shapes, version mismatch).

Run:  uvicorn cleanroute.prediction.fake_core_a:app --port 9000
"""
from __future__ import annotations

import os
import time
from datetime import datetime

import numpy as np
from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel

from .base import UNIT, iso, parse_time
from .mock import MockPredictionProvider


class Pt(BaseModel):
    lat: float
    lon: float
    time: datetime


class PredictBody(BaseModel):
    forecast_version: str = "latest"
    points: list[Pt]


class Faults:
    mode: str = os.environ.get("FAKE_CORE_A_FAULT", "none")  # none|timeout|500|bad_shape|wrong_version|stale
    delay_s: float = 0.0


def make_app(provider: MockPredictionProvider | None = None, api_key: str | None = None) -> FastAPI:
    prov = provider or MockPredictionProvider()
    key = api_key if api_key is not None else os.environ.get("FAKE_CORE_A_API_KEY")
    app = FastAPI(title="Fake Core A prediction service (MOCK DATA)")
    app.state.faults = Faults()

    def guard(x_api_key: str | None):
        if key and x_api_key != key:
            raise HTTPException(401, "invalid API key")
        f = app.state.faults
        if f.mode == "timeout":
            time.sleep(f.delay_s or 30)
        if f.mode == "500":
            raise HTTPException(503, "model server unavailable")

    @app.get("/v1/status")
    def status(x_api_key: str | None = Header(None)):
        guard(x_api_key)
        m = prov.fetch_status()
        gen = m.generated_at
        if app.state.faults.mode == "stale":
            from datetime import timedelta
            gen = gen - timedelta(hours=5)
        return {
            "forecast_version": m.forecast_version, "generated_at": iso(gen), "base_time": iso(m.base_time),
            "steps": [iso(t) for t in m.steps], "unit": UNIT, "grid": m.grid.to_dict(),
            "interpolation": m.interpolation, "source": "fake-core-a", "is_mock": True,
            "data_freshness": {"latest_observation_at": iso(m.data_freshness["latest_observation_at"]),
                               "sensors_active": m.data_freshness["sensors_active"],
                               "sensors_expected": m.data_freshness["sensors_expected"]},
            "status": "ok", "notes": m.notes,
        }

    @app.get("/v1/grid")
    def grid(forecast_version: str = Query(...), valid_time: str = Query(...), x_api_key: str | None = Header(None)):
        guard(x_api_key)
        m = prov.fetch_status()
        if forecast_version != m.forecast_version:
            raise HTTPException(404, f"unknown forecast_version {forecast_version}")
        t = parse_time(valid_time)
        if all(abs((t - s).total_seconds()) > 1 for s in m.steps):
            raise HTTPException(404, "valid_time is not a forecast step")
        f = prov.fetch_grid(m, t)
        vals = f.values
        if app.state.faults.mode == "bad_shape":
            vals = vals[:-1]
        return {
            "forecast_version": "other-version" if app.state.faults.mode == "wrong_version" else m.forecast_version,
            "valid_time": iso(t), "unit": UNIT,
            "values": [[None if np.isnan(v) else round(float(v), 2) for v in row] for row in vals],
            "uncertainty": np.round(f.uncertainty, 2).tolist(),
            "confidence": np.round(f.confidence, 3).tolist(),
        }

    @app.post("/v1/predict")
    def predict(body: PredictBody, x_api_key: str | None = Header(None)):
        guard(x_api_key)
        m = prov.fetch_status()
        if body.forecast_version not in ("latest", m.forecast_version):
            raise HTTPException(404, f"unknown forecast_version {body.forecast_version}")
        res = prov.predict_points(m.forecast_version, [(p.lat, p.lon, parse_time(p.time)) for p in body.points])
        return {"forecast_version": m.forecast_version, "unit": UNIT, "generated_at": iso(m.generated_at), "status": "ok",
                "predictions": [{"lat": r["lat"], "lon": r["lon"], "time": iso(r["time"]),
                                 "pm25": round(r["pm25"], 2), "uncertainty": round(r["uncertainty"], 2)} for r in res]}

    @app.get("/v1/sensors")
    def sensors(x_api_key: str | None = Header(None)):
        guard(x_api_key)
        return {"sensors": prov.sensors()}

    return app


app = make_app()
