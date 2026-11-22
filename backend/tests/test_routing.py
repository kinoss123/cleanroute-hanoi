"""B2: exposure maths, strategies, balanced selection and departure-time comparison."""
import random
from datetime import timedelta

import numpy as np
import pytest

from cleanroute.graph.modes import Mode
from cleanroute.prediction.store import ForecastStore
from cleanroute.routing.engine import OutsideNetworkError, RoutingEngine
from cleanroute.routing.exposure import evaluate, reduction_pct, time_penalty_pct
from cleanroute.routing.search import check_route, search

from .conftest import T0, FunctionProvider, node, spec_around

M = Mode.MOTORCYCLE


def store_for(g, func, res=0.0005, **kw):
    st = ForecastStore(FunctionProvider(func, spec_around(g, res=res), **kw), g, clock=lambda: T0 + timedelta(minutes=1))
    assert st.refresh()["status"] == "updated"
    return st


def test_exposure_formula_constant_field(scenario_graph):
    """E = sum C_i T_i with C constant -> E = C * total minutes."""
    g = scenario_graph
    fc = store_for(g, lambda la, lo, t: 50.0).snapshot()
    edges = search(g, M, node(g, 1), node(g, 9), T0.timestamp()).edges
    ev = evaluate(g, M, edges, T0.timestamp(), fc)
    assert ev.exposure == pytest.approx(50.0 * ev.duration_s / 60, rel=1e-6)
    assert ev.mean_pm25 == pytest.approx(50.0)
    assert ev.distance_m == pytest.approx(float(sum(g.edge_len[e] for e in edges)), rel=1e-5)


def test_exposure_uses_time_of_passage(scenario_graph):
    """PM rises linearly with time: each segment must use its own passage time, not the departure time."""
    g = scenario_graph
    slope = 1.0 / 60  # +1 ug/m3 per minute
    fc = store_for(g, lambda la, lo, t: 20.0 + slope * (t - T0).total_seconds()).snapshot()
    edges = search(g, M, node(g, 1), node(g, 9), T0.timestamp()).edges
    ev = evaluate(g, M, edges, T0.timestamp(), fc)
    tt = g.runtime_py(M)["time"]
    t, expect = 0.0, 0.0
    for e in edges:
        dt = tt[e]
        expect += (20.0 + slope * (t + dt / 2)) * dt / 60
        t += dt
    assert ev.exposure == pytest.approx(expect, rel=1e-4)
    assert ev.exposure > 20.0 * ev.duration_s / 60  # strictly more than using the departure-time value


def test_constant_field_all_strategies_coincide(scenario_graph):
    g = scenario_graph
    fc = store_for(g, lambda la, lo, t: 40.0).snapshot()
    eng = RoutingEngine(g)
    p = eng.plan(M, (g.node_lat[node(g, 1)], g.node_lon[node(g, 1)]), (g.node_lat[node(g, 9)], g.node_lon[node(g, 9)]),
                 T0.timestamp(), fc)
    assert p.routes["fastest"].key == p.routes["cleanest"].key == p.routes["balanced"].key
    assert p.balanced.method == "identical"


def test_cleanest_avoids_hotspot(scenario_graph):
    """A hotspot on the middle row makes the cleanest walking route avoid it."""
    g = scenario_graph
    mid_lat = g.node_lat[node(g, 5)]
    fc = store_for(g, lambda la, lo, t: 20 + 300 * np.exp(-((la - mid_lat) / 0.0002) ** 2)).snapshot()
    eng = RoutingEngine(g)
    o = (g.node_lat[node(g, 4)], g.node_lon[node(g, 4)])
    d = (g.node_lat[node(g, 6)], g.node_lon[node(g, 6)])
    p = eng.plan(Mode.WALK, o, d, T0.timestamp(), fc)
    f, c = p.routes["fastest"], p.routes["cleanest"]
    assert set(int(g.edge_way[e]) for e in f.edges) == {102}
    assert 102 not in {int(g.edge_way[e]) for e in c.edges}
    assert c.exposure < f.exposure and c.duration_s > f.duration_s


def test_strategy_invariants_on_city(city_graph, mock_store):
    g, fc = city_graph, mock_store.snapshot()
    eng = RoutingEngine(g)
    rnd = random.Random(3)
    lat, lon = g.node_lat, g.node_lon
    differs = 0
    for _ in range(25):
        a, b = rnd.randrange(g.n_nodes), rnd.randrange(g.n_nodes)
        try:
            p = eng.plan(M, (lat[a], lon[a]), (lat[b], lon[b]), fc.step_epochs[0], fc)
        except OutsideNetworkError:
            continue
        f, c, bal = p.routes["fastest"], p.routes["cleanest"], p.routes["balanced"]
        for r in (f, c, bal):
            assert check_route(g, M, r.edges) == []
        assert f.duration_s <= c.duration_s + 1e-6 and f.duration_s <= bal.duration_s + 1e-6
        assert c.exposure <= f.exposure + 1e-6 and c.exposure <= bal.exposure + 1e-6
        assert bal.exposure <= f.exposure + 1e-6
        assert (time_penalty_pct(f.duration_s, bal.duration_s) or 0) <= 30 + 1e-6
        score = lambda r: r.duration_s / f.duration_s + r.exposure / f.exposure  # noqa: E731
        assert score(bal) <= 2.0 + 1e-9  # never worse than the fastest route on the balanced score
        if (time_penalty_pct(f.duration_s, c.duration_s) or 0) <= 30:
            assert score(bal) <= score(c) + 1e-9
        differs += f.key != c.key
    assert differs > 0


def test_user_weight(city_graph, mock_store):
    g, fc = city_graph, mock_store.snapshot()
    eng = RoutingEngine(g)
    o, d = (21.0, 105.79), (21.06, 105.86)
    p1 = eng.plan(M, o, d, fc.step_epochs[0], fc, weight_time=1.0)
    p0 = eng.plan(M, o, d, fc.step_epochs[0], fc, weight_time=0.0)
    assert p1.routes["balanced"].duration_s == pytest.approx(p1.routes["fastest"].duration_s, rel=1e-3)
    assert p0.routes["balanced"].exposure == pytest.approx(p0.routes["cleanest"].exposure, rel=1e-3)


def test_no_forecast_only_fastest(city_graph):
    eng = RoutingEngine(city_graph)
    p = eng.plan(M, (21.0, 105.79), (21.06, 105.86), T0.timestamp(), None)
    assert list(p.routes) == ["fastest"] and p.routes["fastest"].exposure is None and not p.pollution_enabled


def test_outside_network(city_graph):
    with pytest.raises(OutsideNetworkError):
        RoutingEngine(city_graph).plan(M, (20.5, 105.0), (21.03, 105.83), T0.timestamp(), None)


def test_departure_options(city_graph, mock_store):
    fc = mock_store.snapshot()
    eng = RoutingEngine(city_graph)
    departs = [fc.step_epochs[0] + 3600 * k for k in range(4)]
    _, _, opts = eng.departure_options(M, (21.0, 105.79), (21.06, 105.86), departs, fc)
    assert len(opts) == 4
    assert len({o.fastest.key for o in opts}) == 1           # static travel times -> same fastest path
    assert len({round(o.fastest.exposure, 3) for o in opts}) > 1  # but exposure depends on departure
    for o in opts:
        assert o.cleanest.exposure <= o.fastest.exposure + 1e-6


def test_metrics_helpers():
    assert reduction_pct(100, 80) == pytest.approx(20)
    assert time_penalty_pct(600, 660) == pytest.approx(10)
    assert reduction_pct(0, 0) is None


def test_compiled_kernel_matches_reference(city_graph, mock_store):
    from cleanroute.routing.search import search_py
    g, fc = city_graph, mock_store.snapshot()
    rnd = random.Random(11)
    nodes = g.runtime(M)["tree_nodes"]
    for _ in range(15):
        a, b = int(rnd.choice(nodes)), int(rnd.choice(nodes))
        for wt, we in ((1.0, 0.0), (1e-6, 1.0), (0.5 / 600, 0.5 / 400)):
            r1 = search(g, M, a, b, fc.step_epochs[0], wt, we, fc)
            r2 = search_py(g, M, a, b, fc.step_epochs[0], wt, we, fc.pm_function(), fc.pm_min)
            assert r1.cost == pytest.approx(r2.cost, rel=1e-9, abs=1e-9)


def test_balanced_respects_time_limit(scenario_graph):
    """The walking detour around a strong hotspot costs ~80 % extra time for a large exposure cut.
    Within a 30 % limit balanced must stay fastest; with a 300 % limit the detour wins on time% + exposure%."""
    g = scenario_graph
    mid_lat = g.node_lat[node(g, 5)]
    fc = store_for(g, lambda la, lo, t: 10 + 900 * np.exp(-((la - mid_lat) / 0.0001) ** 2), res=0.00005).snapshot()
    eng = RoutingEngine(g)
    o = (g.node_lat[node(g, 4)], g.node_lon[node(g, 4)])
    d = (g.node_lat[node(g, 6)], g.node_lon[node(g, 6)])
    p = eng.plan(Mode.WALK, o, d, T0.timestamp(), fc)
    assert p.routes["balanced"].key == p.routes["fastest"].key
    p2 = eng.plan(Mode.WALK, o, d, T0.timestamp(), fc, max_time_penalty_pct=300)
    assert p2.routes["balanced"].key == p2.routes["cleanest"].key
