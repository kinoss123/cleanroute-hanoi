from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from cleanroute.graph.build import build_graph
from cleanroute.graph.synthetic import scenario_network, synthetic_city
from cleanroute.prediction.base import ForecastMeta, GridField, GridSpec, PredictionProvider
from cleanroute.prediction.mock import FixedClock, MockPredictionProvider
from cleanroute.prediction.store import ForecastStore

FIXTURES = Path(__file__).parent / "fixtures"
T0 = datetime(2026, 10, 20, 10, 0, tzinfo=timezone.utc)  # 17:00 Hanoi time


@pytest.fixture(scope="session")
def scenario_graph(tmp_path_factory):
    path = FIXTURES / "scenario.osm"
    if not path.exists():
        scenario_network(path)
    g = build_graph(path, source_note="SYNTHETIC scenario fixture")
    return g


@pytest.fixture(scope="session")
def city_graph(tmp_path_factory):
    p = tmp_path_factory.mktemp("city") / "city.osm"
    synthetic_city(p, rows=36, cols=32)
    return build_graph(p, source_note="SYNTHETIC city fixture")


def node(g, osm_id: int) -> int:
    return int(np.nonzero(g.node_osm == osm_id)[0][0])


class FunctionProvider(PredictionProvider):
    """Analytic test field f(lat, lon, t) on a fine grid. Test-only."""
    name = "function"
    is_mock = True

    def __init__(self, func, spec: GridSpec, base: datetime = T0, steps: int = 13, step_min: int = 30,
                 version: str = "test-001", unc: float = 2.0, conf_func=None):
        self.func, self.spec, self.base = func, spec, base
        self.n, self.step_min, self.version, self.unc = steps, step_min, version, unc
        self.conf_func = conf_func
        r = spec.lat0 + np.arange(spec.nrows) * spec.dlat
        c = spec.lon0 + np.arange(spec.ncols) * spec.dlon
        self.lat, self.lon = np.meshgrid(r, c, indexing="ij")
        self.calls = 0

    def fetch_status(self):
        self.calls += 1
        steps = [self.base + timedelta(minutes=self.step_min * k) for k in range(self.n)]
        return ForecastMeta(self.version, self.base, self.base, steps, self.spec, source="test", is_mock=True)

    def fetch_grid(self, meta, valid_time):
        v = np.asarray(self.func(self.lat, self.lon, valid_time), dtype=np.float32) * np.ones_like(self.lat, dtype=np.float32)
        conf = None if self.conf_func is None else np.asarray(self.conf_func(self.lat, self.lon), dtype=np.float32)
        return GridField(valid_time, v, np.full_like(v, self.unc), conf)


def spec_around(g, res=0.0005, margin=0.003) -> GridSpec:
    s, n = g.node_lat.min() - margin, g.node_lat.max() + margin
    w, e = g.node_lon.min() - margin, g.node_lon.max() + margin
    return GridSpec(s + res / 2, w + res / 2, res, res, int((n - s) / res) + 1, int((e - w) / res) + 1)


@pytest.fixture
def clock():
    return FixedClock(T0 + timedelta(minutes=5))


@pytest.fixture
def mock_store(city_graph, clock):
    st = ForecastStore(MockPredictionProvider(clock=clock), city_graph, clock=clock)
    st.refresh()
    return st
