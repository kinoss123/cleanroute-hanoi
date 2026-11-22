"""B1: road graph construction and per-mode traffic rules on the scenario network."""
import numpy as np
import pytest

from cleanroute.graph.build import build_graph
from cleanroute.graph.model import RoadGraph
from cleanroute.graph.modes import Mode, directional_access, speed_kmh
from cleanroute.routing.engine import RoutingEngine
from cleanroute.routing.search import check_route, search

from .conftest import FIXTURES, node

M, E, B, W = Mode.MOTORCYCLE, Mode.EBIKE, Mode.BICYCLE, Mode.WALK


def route(g, mode, a, b):
    edges = search(g, mode, node(g, a), node(g, b), 0.0).edges
    assert check_route(g, mode, edges) == []
    return edges


def ways(g, edges):
    return [int(g.edge_way[e]) for e in edges]


def nodes_of(g, edges):
    return [int(g.node_osm[g.edge_u[edges[0]]])] + [int(g.node_osm[g.edge_v[e]]) for e in edges]


# ---------------------------------------------------------------- tag rules
@pytest.mark.parametrize("tags,expect", [
    ({"highway": "residential"}, {M: (1, 1), E: (1, 1), B: (1, 1), W: (1, 1)}),
    ({"highway": "residential", "oneway": "yes"}, {M: (1, 0), E: (1, 0), B: (1, 0), W: (1, 1)}),
    ({"highway": "residential", "oneway": "-1"}, {M: (0, 1), B: (0, 1), W: (1, 1)}),
    ({"highway": "residential", "oneway": "yes", "oneway:bicycle": "no"}, {M: (1, 0), E: (1, 1), B: (1, 1)}),
    ({"highway": "primary", "junction": "roundabout"}, {M: (1, 0), W: (1, 1)}),
    ({"highway": "motorway"}, {M: (0, 0), E: (0, 0), B: (0, 0), W: (0, 0)}),
    ({"highway": "trunk", "motorcycle": "no"}, {M: (0, 0), E: (1, 1), W: (1, 1)}),
    ({"highway": "trunk", "motorroad": "yes"}, {M: (1, 1), E: (0, 0), B: (0, 0), W: (0, 0)}),
    ({"highway": "footway"}, {M: (0, 0), B: (0, 0), W: (1, 1)}),
    ({"highway": "footway", "bicycle": "yes"}, {M: (0, 0), E: (1, 1), B: (1, 1)}),
    ({"highway": "cycleway"}, {M: (0, 0), E: (1, 1), B: (1, 1), W: (1, 1)}),
    ({"highway": "service", "access": "private"}, {M: (0, 0), W: (0, 0)}),
    ({"highway": "service", "access": "no", "foot": "yes"}, {M: (0, 0), W: (1, 1)}),
    ({"highway": "residential", "motor_vehicle": "no"}, {M: (0, 0), E: (1, 1)}),
    ({"highway": "residential", "bicycle": "no", "electric_bicycle": "yes"}, {B: (0, 0), E: (1, 1)}),
    ({"highway": "pedestrian"}, {M: (0, 0), E: (0, 0), W: (1, 1)}),
])
def test_directional_access(tags, expect):
    acc = directional_access(tags)
    for mode, (f, b) in expect.items():
        assert acc[mode] == (bool(f), bool(b)), (tags, mode)


def test_not_routable():
    assert directional_access({"highway": "construction"}) is None
    assert directional_access({"highway": "proposed"}) is None
    assert directional_access({"building": "yes"}) is None


def test_speed_model_caps():
    assert speed_kmh({"highway": "primary"}, Mode.EBIKE) <= 25
    assert speed_kmh({"highway": "primary", "maxspeed": "20"}, Mode.MOTORCYCLE) == pytest.approx(15)
    assert speed_kmh({"highway": "steps"}, Mode.WALK) == pytest.approx(2.0)
    assert speed_kmh({"highway": "trunk"}, Mode.MOTORCYCLE) > speed_kmh({"highway": "residential"}, Mode.MOTORCYCLE)


# ---------------------------------------------------------- graph structure
def test_excluded_ways(scenario_graph):
    g = scenario_graph
    present = set(g.edge_way.tolist())
    assert 110 not in present  # motorway: nobody may use it
    assert 111 not in present  # access=private


def test_geometry_and_length(scenario_graph):
    g = scenario_graph
    e = next(e for e in range(g.n_edges) if g.edge_way[e] == 103 and g.node_osm[g.edge_u[e]] == 1)
    geom = g.edge_geometry(e)
    assert len(geom) == 3  # shape point kept inside the edge
    assert 95 < g.edge_len[e] < 115


def test_signal_delay(scenario_graph):
    g = scenario_graph
    e = next(e for e in range(g.n_edges) if g.edge_way[e] == 102 and g.node_osm[g.edge_u[e]] == 4 and g.node_osm[g.edge_v[e]] == 5)
    free = g.edge_len[e] / (speed_kmh({"highway": "tertiary"}, M) / 3.6)
    assert g.edge_time[int(M), e] == pytest.approx(free + 20, rel=1e-4)


def test_deterministic_build_and_roundtrip(scenario_graph, tmp_path):
    g2 = build_graph(FIXTURES / "scenario.osm")
    for name in ("edge_u", "edge_v", "edge_len", "edge_time", "edge_modes", "r_via_node"):
        assert np.array_equal(getattr(scenario_graph, name), getattr(g2, name))
    p = tmp_path / "g.npz"
    g2.save(p)
    g3 = RoadGraph.load(p)
    assert g3.n_edges == g2.n_edges and g3.meta["source_sha256"] == g2.meta["source_sha256"]
    assert np.array_equal(g3.node_main, g2.node_main)


# ------------------------------------------------------- routing scenarios
def test_oneway_respected_by_motorcycle(scenario_graph):
    g = scenario_graph
    r = route(g, M, 3, 1)
    assert 101 not in ways(g, r)
    assert nodes_of(g, r)[0] == 3 and nodes_of(g, r)[-1] == 1


def test_walking_ignores_oneway(scenario_graph):
    g = scenario_graph
    assert ways(g, route(g, W, 3, 1)) == [101, 101]


def test_bicycle_contraflow(scenario_graph):
    g = scenario_graph
    assert ways(g, route(g, B, 3, 1)) == [101, 101]
    assert ways(g, route(g, E, 3, 1)) == [101, 101]


def test_motorcycle_ban(scenario_graph):
    g = scenario_graph
    assert 107 not in ways(g, route(g, M, 5, 8))
    assert ways(g, route(g, B, 5, 8)) == [107]


def test_footway_only_for_walking(scenario_graph):
    g = scenario_graph
    assert ways(g, route(g, W, 2, 5)) == [106]
    for mode in (M, E, B):
        assert 106 not in ways(g, route(g, mode, 2, 5))


def test_turn_restriction(scenario_graph):
    g = scenario_graph
    moto = route(g, M, 1, 5)
    assert nodes_of(g, moto) == [1, 2, 3, 6, 5]  # the short way would need the banned turn at n4
    assert ways(g, route(g, B, 1, 5)) == [103, 102]  # bicycles are exempt (except=bicycle)
    assert ways(g, route(g, W, 1, 5)) in ([103, 102], [101, 106])


def test_roundabout_direction(scenario_graph):
    g = scenario_graph
    assert nodes_of(g, route(g, M, 72, 73)) == [72, 71, 73]
    assert nodes_of(g, route(g, W, 72, 73)) == [72, 73]


def test_snap_avoids_islands(scenario_graph):
    g = scenario_graph
    eng = RoutingEngine(g)
    s = eng.snap(M, *g.node_lat[[node(g, 81)]], *g.node_lon[[node(g, 81)]])
    assert int(g.node_osm[s.node]) not in (81, 82)
    assert g.meta["components"]["motorcycle"]["components"] == 2
