"""B3/B5: HTTP adapter against the reference Core A service, validation, fallback and versioning."""
from datetime import timedelta

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from cleanroute.prediction.base import PredictionError
from cleanroute.prediction.fake_core_a import make_app
from cleanroute.prediction.grid import bilinear, time_weights
from cleanroute.prediction.http import HttpPredictionProvider
from cleanroute.prediction.mock import MockPredictionProvider
from cleanroute.prediction.store import ForecastStore

from .conftest import T0, FunctionProvider, spec_around


def http_provider(fake_app, api_key="k1"):
    tc = TestClient(fake_app)

    def handler(req: httpx.Request) -> httpx.Response:
        r = tc.request(req.method, req.url.path, params=dict(req.url.params), content=req.content,
                       headers={k: v for k, v in req.headers.items() if k.lower() != "host"})
        return httpx.Response(r.status_code, content=r.content, headers=r.headers)

    return HttpPredictionProvider("http://core-a", api_key, timeout_s=2, retries=1, transport=httpx.MockTransport(handler))


@pytest.fixture
def fake(clock):
    return make_app(MockPredictionProvider(clock=clock), api_key="k1")


def test_http_adapter_roundtrip(fake, city_graph, clock):
    prov = http_provider(fake)
    st = ForecastStore(prov, city_graph, clock=clock)
    assert st.refresh()["status"] == "updated"
    local = ForecastStore(MockPredictionProvider(clock=clock), city_graph, clock=clock)
    local.refresh()
    a, b = st.snapshot(), local.snapshot()
    assert a.version == b.version
    assert np.allclose(a.edge_pm, b.edge_pm, atol=0.02)  # same field after JSON round trip (2 decimals)
    pts = prov.predict_points(a.version, [(21.03, 105.81, a.meta.steps[1])])
    assert pts[0]["pm25"] == pytest.approx(float(a.points([21.03], [105.81], [a.meta.steps[1]])[0][0]), abs=0.6)


def test_http_adapter_auth(fake):
    with pytest.raises(PredictionError):
        http_provider(fake, api_key="wrong").fetch_status()


@pytest.mark.parametrize("fault", ["500", "bad_shape", "wrong_version"])
def test_faults_keep_previous_version(fake, city_graph, clock, fault):
    st = ForecastStore(http_provider(fake), city_graph, clock=clock)
    assert st.refresh()["status"] == "updated"
    v1 = st.snapshot().version
    fake.state.faults.mode = fault
    clock.advance(minutes=20)  # a new version would be due
    res = st.refresh()
    assert res["status"] == "error"
    assert st.snapshot().version == v1  # still serving the last good version
    assert st.last_error


def test_timeout(fake, city_graph, clock):
    fake.state.faults.mode, fake.state.faults.delay_s = "timeout", 0.0
    prov = http_provider(fake)
    prov.client.timeout = httpx.Timeout(0.001)
    # MockTransport ignores timeouts, so simulate one through the transport
    prov.client._transport = httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=r)))
    st = ForecastStore(prov, city_graph, clock=clock)
    assert st.refresh()["status"] == "error" and st.snapshot() is None
    assert st.freshness().level == "unavailable"


def test_stale_from_provider(fake, city_graph, clock):
    fake.state.faults.mode = "stale"
    st = ForecastStore(http_provider(fake), city_graph, clock=clock)
    st.refresh()
    fr = st.freshness()
    assert fr.level == "expired" and not fr.pollution_enabled


def test_validation_rejects_bad_values(city_graph, clock):
    prov = FunctionProvider(lambda la, lo, t: -5.0, spec_around(city_graph, res=0.005))
    st = ForecastStore(prov, city_graph, clock=lambda: T0 + timedelta(minutes=1))
    assert st.refresh()["status"] == "error" and "outside 0..1000" in st.last_error


def test_unchanged_version_not_reloaded(city_graph, clock):
    st = ForecastStore(MockPredictionProvider(clock=clock), city_graph, clock=clock)
    assert st.refresh()["status"] == "updated"
    clock.advance(minutes=3)
    assert st.refresh()["status"] == "unchanged"


def test_keep_versions_bounded(city_graph, clock):
    st = ForecastStore(MockPredictionProvider(clock=clock), city_graph, keep_versions=2, clock=clock)
    for _ in range(4):
        st.refresh()
        clock.advance(minutes=15)
    assert len(st.versions()) == 2


def test_bilinear_rules():
    from cleanroute.prediction.base import GridSpec
    spec = GridSpec(0.0, 0.0, 1.0, 1.0, 2, 2)
    v = np.array([[0.0, 10.0], [20.0, 30.0]])
    assert bilinear(spec, v, [0.5], [0.5])[0] == pytest.approx(15.0)
    assert bilinear(spec, v, [0.0], [1.0])[0] == pytest.approx(10.0)
    assert bilinear(spec, v, [-0.4], [0.0])[0] == pytest.approx(0.0)  # within half a cell: clamped
    assert np.isnan(bilinear(spec, v, [-0.6], [0.0])[0])            # further out: no data
    vn = v.copy(); vn[0, 0] = np.nan
    assert bilinear(spec, vn, [0.5], [0.5])[0] == pytest.approx(20.0)  # NaN neighbour dropped
    assert time_weights([0, 100, 200], 150) == (1, 2, 0.5, False)
    assert time_weights([0, 100, 200], 500)[3] is True
