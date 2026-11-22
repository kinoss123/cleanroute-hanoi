"""B3: backend API with the mock adapter (automated integration tests)."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from cleanroute.api.app import create_app
from cleanroute.config import Settings
from cleanroute.prediction.mock import MockPredictionProvider

from .conftest import T0

O = {"lat": 21.000, "lon": 105.790}
D = {"lat": 21.060, "lon": 105.860}


@pytest.fixture
def client(city_graph, clock, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    app = create_app(Settings(log_json=False), graph=city_graph, provider=MockPredictionProvider(clock=clock),
                     start_refresher=False, clock=clock)
    with TestClient(app) as c:
        c.clock = clock
        yield c


def test_health_and_meta(client):
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["graph"]["loaded"] and h["forecast"]["version"].startswith("mock-")
    m = client.get("/meta").json()
    assert m["display_timezone"] == "Asia/Ho_Chi_Minh" and "motorcycle" in m["modes"]
    assert "SYNTHETIC" in m["graph"]["source_note"]


def test_status(client):
    s = client.get("/pollution/status").json()
    assert s["is_mock"] and s["unit"] == "ug/m3" and len(s["steps"]) == 13
    assert s["freshness"]["level"] == "fresh"
    assert any(w["code"] == "MOCK_DATA" for w in s["freshness"]["warnings"])


def test_routes_three_strategies(client):
    r = client.post("/routes", json={"origin": O, "destination": D, "mode": "motorcycle"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(b["by_strategy"]) == {"fastest", "cleanest", "balanced"}
    routes = {x["id"]: x for x in b["routes"]}
    fast = routes[b["by_strategy"]["fastest"]]
    clean = routes[b["by_strategy"]["cleanest"]]
    assert fast["vs_fastest"]["exposure_reduction_pct"] == 0
    assert clean["exposure"] <= fast["exposure"] and clean["duration_s"] >= fast["duration_s"]
    assert len(fast["geometry"]) >= 2 and fast["steps"]
    assert len(fast["segments"]["pm25"]) == len(fast["segments"]["start_index"])
    assert b["forecast"]["version"] == client.get("/pollution/status").json()["forecast_version"]
    assert b["recommendation"]["strategy"] in ("fastest", "cleanest", "balanced")
    assert any("not the amount of PM2.5 actually inhaled" in a for a in b["assumptions"])


def test_routes_cache_and_same_version(client):
    body = {"origin": O, "destination": D, "mode": "ebike"}
    a = client.post("/routes", json=body).json()
    b = client.post("/routes", json=body).json()
    assert not a["cached"] and b["cached"] and a["forecast"]["version"] == b["forecast"]["version"]


def test_invalid_inputs(client):
    assert client.post("/routes", json={"origin": O, "destination": D, "mode": "car"}).status_code == 422
    r = client.post("/routes", json={"origin": {"lat": 10.8, "lon": 106.6}, "destination": D})
    assert r.status_code == 400 and r.json()["error"]["code"] == "OUTSIDE_STUDY_AREA"
    r = client.post("/routes", json={"origin": O, "destination": D, "departure_time": "2026-10-20T10:00:00"})
    assert r.status_code == 422  # naive timestamp
    late = (T0 + timedelta(hours=9)).isoformat()
    r = client.post("/routes", json={"origin": O, "destination": D, "departure_time": late})
    assert r.status_code == 400 and r.json()["error"]["code"] == "DEPARTURE_OUT_OF_RANGE"


def test_heatmap(client):
    m = client.get("/pollution/map", params={"step": 4}).json()
    g = m["grid"]
    assert len(m["values"]) == g["nrows"] and len(m["values"][0]) == g["ncols"]
    assert m["valid_time"] == m["steps"][4] and m["is_mock"]
    assert client.get("/pollution/map", params={"step": 99}).status_code == 400
    v = m["forecast_version"]
    assert client.get("/pollution/map", params={"forecast_version": v}).status_code == 200
    r = client.get("/pollution/map", params={"forecast_version": "nope"})
    assert r.status_code == 409 and r.json()["error"]["details"]["current_version"] == v


def test_point_query_forms(client):
    t = "2026-10-20T11:00:00Z"
    a = client.post("/pollution/query", json={"points": [{"lat": 21.03, "lon": 105.81, "time": t}]}).json()
    b = client.post("/pollution/query", json={"coordinates": [{"lat": 21.03, "lon": 105.81}, {"lat": 21.02, "lon": 105.84}],
                                              "timestamps": [t]}).json()
    assert a["predictions"][0]["pm25"] == b["predictions"][0]["pm25"]
    assert len(b["predictions"]) == 2 and b["forecast_version"] == a["forecast_version"]
    bad = client.post("/pollution/query", json={"coordinates": [O, D, O], "timestamps": [t, t]})
    assert bad.status_code == 422
    out = client.post("/pollution/query", json={"points": [{"lat": 25.0, "lon": 105.81, "time": t}]}).json()
    assert out["predictions"][0]["status"] == "no_data"


def test_point_query_matches_route_field(client):
    """Grid and coordinate answers come from the same version and interpolation rule."""
    st = client.app.state.cr
    fc = st.store.snapshot()
    from cleanroute.prediction.grid import bilinear
    f = fc.bundle.fields[2]
    expect = float(bilinear(fc.meta.grid, f.values, [21.031], [105.823])[0])
    got = client.post("/pollution/query", json={"points": [{"lat": 21.031, "lon": 105.823, "time": f.valid_time.isoformat()}]}).json()
    assert got["predictions"][0]["pm25"] == pytest.approx(expect, abs=0.01)


def test_departure_comparison(client):
    r = client.post("/routes/departure", json={"origin": O, "destination": D, "mode": "motorcycle", "step_minutes": 60})
    assert r.status_code == 200, r.text
    b = r.json()
    assert 3 <= len(b["options"]) <= 4
    best = b["options"][b["recommended_index"]]["cleanest"]["exposure"]
    assert all(best <= o["cleanest"]["exposure"] for o in b["options"])


def test_expired_forecast_disables_pollution(client):
    client.clock.advance(hours=4)  # forecast now 4 h old (> 180 min) -> expired
    b = client.post("/routes", json={"origin": O, "destination": D}).json()
    assert list(b["by_strategy"]) == ["fastest"]
    assert b["recommendation"]["confidence"] == "none"
    assert any(w["code"] == "PREDICTION_EXPIRED" for w in b["warnings"])
    assert client.post("/routes/departure", json={"origin": O, "destination": D}).status_code == 503


def test_refresh_webhook_and_version_switch(client):
    st = client.app.state.cr
    v1 = st.store.snapshot().version
    assert client.post("/internal/forecast-updated").status_code == 401
    client.clock.advance(minutes=20)
    r = client.post("/internal/forecast-updated", headers={"X-Admin-Token": "s3cret"}).json()
    assert r["status"] == "updated" and r["forecast_version"] != v1
    assert v1 in st.store.versions()  # previous version still served for pinned clients
    assert client.get("/pollution/map", params={"forecast_version": v1}).status_code == 200


def test_metrics(client):
    client.post("/routes", json={"origin": O, "destination": D})
    text = client.get("/metrics").text
    assert "cleanroute_http_requests_total" in text and "cleanroute_route_compute_ms_bucket" in text
