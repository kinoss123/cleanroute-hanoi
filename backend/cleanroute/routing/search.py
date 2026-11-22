"""Edge-based, time-dependent A* search.

The search state is a directed edge, not a node. That lets us enforce OSM turn
restrictions (from-way / via-node / to-way) and forbid U-turns exactly.

Generalised cost of entering edge e at time t (seconds since epoch):

    dt_e   = static travel time of e for the mode (s)
    pm_e   = predicted PM2.5 on e at the moment of passing its middle, t + dt_e/2
    cost_e = w_time * dt_e + w_exp * pm_e * dt_e / 60

  * fastest : w_time = 1, w_exp = 0               (exact)
  * cleanest: w_time = tiny tie-breaker, w_exp = 1
  * weighted: w_time = a / T_ref, w_exp = (1 - a) / E_ref  (normalised, see balanced)

Because travel times are static, the arrival time at a node depends only on
the path taken so far. Label-setting on the generalised cost with the arrival
time carried along the best label is exact for the fastest objective and a
very close approximation for exposure (PM2.5 changes on a 30-60 min scale,
segments take seconds). The exact exposure of the returned path is always
re-evaluated afterwards by routing.exposure.evaluate.
"""
from __future__ import annotations

import heapq
import math
import os
from dataclasses import dataclass

import numpy as np

try:  # compiled kernel; the pure-Python reference below is used if numba is missing
    if os.environ.get("CLEANROUTE_DISABLE_NUMBA") == "1":
        raise ImportError
    from numba import njit
    HAVE_NUMBA = True
except ImportError:  # pragma: no cover
    HAVE_NUMBA = False

from ..graph.model import RoadGraph
from ..graph.modes import Mode

M_PER_DEG_LAT = 111_195.0


class NoRouteError(LookupError):
    pass


@dataclass
class SearchResult:
    edges: list[int]
    cost: float
    settled: int


def search(graph: RoadGraph, mode: Mode, source: int, target: int, depart_epoch: float,
           w_time: float = 1.0, w_exp: float = 0.0, fc=None) -> SearchResult:
    """Run the search. fc is an ActiveForecast (required when w_exp > 0)."""
    if not HAVE_NUMBA:
        pm = fc.pm_function() if fc is not None else None
        return search_py(graph, mode, source, target, depart_epoch, w_time, w_exp, pm, fc.pm_min if fc else 0.0)
    if source == target:
        return SearchResult([], 0.0, 0)
    rt = graph.runtime(mode)
    sh = graph.shared_runtime()
    use_exp = w_exp > 0 and fc is not None
    if use_exp:
        pm, steps, floor = fc.pm_matrix(), fc.steps_array(), fc.pm_min
    else:
        pm, steps, floor = _EMPTY_PM, _EMPTY_STEPS, 0.0
    edges, cost, settled = _kernel(
        rt["out_off"], rt["out_e"], rt["time_np"], rt["r_off"], rt["r_from"], rt["r_to"], rt["r_kind"],
        sh["v_np"], sh["way_np"], sh["twin_np"], sh["lat_np"], sh["lon_np"],
        source, target, float(depart_epoch), float(w_time), float(w_exp), use_exp, pm, steps,
        float(floor), float(rt["max_speed_ms"]))
    if settled < 0:
        raise NoRouteError(f"no {mode.key} route between nodes {source} and {target}")
    return SearchResult(edges.tolist(), float(cost), int(settled))


_EMPTY_PM = np.zeros((1, 1), dtype=np.float64)
_EMPTY_STEPS = np.zeros(1, dtype=np.float64)


def _kernel_py(out_off, out_e, tt, r_off, r_from, r_to, r_kind, V, WAY, TWIN, lat, lon,
               source, target, depart, w_time, w_exp, use_exp, pm, steps, pm_floor, vmax):
    E = V.shape[0]
    best = np.full(E, np.inf)
    arr = np.zeros(E)
    parent = np.full(E, -1, dtype=np.int64)
    done = np.zeros(E, dtype=np.bool_)
    S = steps.shape[0]
    tlat, tlon = lat[target], lon[target]
    kx = math.cos(tlat * math.pi / 180.0) * 111195.0
    h_scale = (w_time + (w_exp * pm_floor / 60.0 if use_exp else 0.0)) / vmax * 0.999
    heap = [(0.0, 0.0, np.int64(-1))]
    heap.pop()

    for i in range(out_off[source], out_off[source + 1]):
        e = out_e[i]
        dt = tt[e]
        c = w_time * dt
        if use_exp:
            c += w_exp * _pm_at(pm, steps, S, e, depart + dt * 0.5) * dt / 60.0
        if c < best[e]:
            best[e] = c
            arr[e] = depart + dt
            n = V[e]
            dy = (lat[n] - tlat) * 111195.0
            dx = (lon[n] - tlon) * kx
            heapq.heappush(heap, (c + math.sqrt(dx * dx + dy * dy) * h_scale, c, np.int64(e)))
    settled = 0
    while len(heap) > 0:
        item = heapq.heappop(heap)
        c = item[1]
        f = item[2]
        if done[f] or c > best[f]:
            continue
        done[f] = True
        settled += 1
        n = V[f]
        if n == target:
            k = 0
            x = f
            while x != -1:
                k += 1
                x = parent[x]
            path = np.empty(k, dtype=np.int64)
            x = f
            for j in range(k - 1, -1, -1):
                path[j] = x
                x = parent[x]
            return path, c, settled
        t_n = arr[f]
        a, b = out_off[n], out_off[n + 1]
        multi = (b - a) > 1
        wf = WAY[f]
        tw = TWIN[f]
        ra, rb = r_off[n], r_off[n + 1]
        for i in range(a, b):
            e = out_e[i]
            if e == tw and multi:
                continue
            if rb > ra:
                we = WAY[e]
                blocked = False
                for j in range(ra, rb):
                    if r_from[j] == wf:
                        if (r_kind[j] == 0 and r_to[j] == we) or (r_kind[j] == 1 and r_to[j] != we):
                            blocked = True
                            break
                if blocked:
                    continue
            dt = tt[e]
            ce = c + w_time * dt
            if use_exp:
                ce += w_exp * _pm_at(pm, steps, S, e, t_n + dt * 0.5) * dt / 60.0
            if ce < best[e]:
                best[e] = ce
                arr[e] = t_n + dt
                parent[e] = f
                m = V[e]
                dy = (lat[m] - tlat) * 111195.0
                dx = (lon[m] - tlon) * kx
                heapq.heappush(heap, (ce + math.sqrt(dx * dx + dy * dy) * h_scale, ce, np.int64(e)))
    return np.empty(0, dtype=np.int64), np.inf, -1


def _pm_at_py(pm, steps, S, e, t):
    if S == 1 or t <= steps[0]:
        return pm[0, e]
    if t >= steps[S - 1]:
        return pm[S - 1, e]
    k = 0
    while steps[k + 1] < t:
        k += 1
    w = (t - steps[k]) / (steps[k + 1] - steps[k])
    return (1.0 - w) * pm[k, e] + w * pm[k + 1, e]


if HAVE_NUMBA:
    _pm_at = njit(cache=True, inline="always")(_pm_at_py)
    _kernel = njit(cache=True, nogil=True)(_kernel_py)
else:  # pragma: no cover
    _pm_at = _pm_at_py
    _kernel = _kernel_py


def warmup(graph: RoadGraph) -> None:
    """Trigger JIT compilation (a few seconds on first run, cached on disk afterwards)."""
    for mode in Mode:
        rt = graph.runtime(mode)
        if rt["tree"] is None:
            continue
        n = int(rt["tree_nodes"][0])
        try:
            search(graph, mode, n, int(rt["tree_nodes"][-1]), 0.0)
        except NoRouteError:
            pass
        break


def search_py(graph: RoadGraph, mode: Mode, source: int, target: int, depart_epoch: float,
              w_time: float = 1.0, w_exp: float = 0.0, pm=None, pm_floor: float = 0.0) -> SearchResult:
    """Pure-Python reference implementation (same semantics as the compiled kernel)."""
    if source == target:
        return SearchResult([], 0.0, 0)
    rt = graph.runtime_py(mode)
    sh = graph.shared_py()
    out = rt["out"]
    tt = rt["time"]
    restr = rt["restr"]
    V = sh["v"]
    WAY = sh["way"]
    TWIN = sh["twin"]
    lat, lon = sh["lat"], sh["lon"]
    use_exp = w_exp > 0 and pm is not None

    tlat, tlon = lat[target], lon[target]
    kx = math.cos(math.radians(tlat)) * M_PER_DEG_LAT
    vmax = rt["max_speed_ms"]
    # admissible: straight-line distance at max speed, cheapest possible air
    h_scale = (w_time + (w_exp * pm_floor / 60.0 if use_exp else 0.0)) / vmax

    def h(n: int) -> float:
        dy = (lat[n] - tlat) * M_PER_DEG_LAT
        dx = (lon[n] - tlon) * kx
        return math.sqrt(dx * dx + dy * dy) * h_scale * 0.999

    best: dict[int, float] = {}
    arr: dict[int, float] = {}
    parent: dict[int, int] = {}
    heap: list[tuple[float, float, int]] = []
    hv: dict[int, float] = {}

    for e in out[source]:
        dt = tt[e]
        c = w_time * dt
        if use_exp:
            c += w_exp * pm(e, depart_epoch + dt * 0.5) * dt / 60.0
        if c < best.get(e, math.inf):
            best[e] = c
            arr[e] = depart_epoch + dt
            parent[e] = -1
            n = V[e]
            hn = hv.get(n)
            if hn is None:
                hn = hv[n] = h(n)
            heapq.heappush(heap, (c + hn, c, e))

    settled = 0
    done: set[int] = set()
    while heap:
        _, c, f = heapq.heappop(heap)
        if f in done or c > best.get(f, math.inf):
            continue
        done.add(f)
        settled += 1
        n = V[f]
        if n == target:
            edges = []
            x = f
            while x != -1:
                edges.append(x)
                x = parent[x]
            edges.reverse()
            return SearchResult(edges, c, settled)
        t_n = arr[f]
        outs = out[n]
        rs = restr.get(n)
        wf = WAY[f]
        tw = TWIN[f]
        multi = len(outs) > 1
        for e in outs:
            if e == tw and multi:
                continue  # no U-turns except at dead ends
            if rs is not None:
                we = WAY[e]
                blocked = False
                for fw, tw_, kind in rs:
                    if fw == wf and ((kind == 0 and tw_ == we) or (kind == 1 and tw_ != we)):
                        blocked = True
                        break
                if blocked:
                    continue
            dt = tt[e]
            ce = c + w_time * dt
            if use_exp:
                ce += w_exp * pm(e, t_n + dt * 0.5) * dt / 60.0
            if ce < best.get(e, math.inf):
                best[e] = ce
                arr[e] = t_n + dt
                parent[e] = f
                m = V[e]
                hm = hv.get(m)
                if hm is None:
                    hm = hv[m] = h(m)
                heapq.heappush(heap, (ce + hm, ce, e))
    raise NoRouteError(f"no {mode.key} route between nodes {source} and {target}")


def check_route(graph: RoadGraph, mode: Mode, edges: list[int]) -> list[str]:
    """Independent validity check of a route for a mode (used by tests and the benchmark)."""
    problems = []
    rt = graph.runtime_py(mode)
    sh = graph.shared_py()
    for i, e in enumerate(edges):
        if not (int(graph.edge_modes[e]) & mode.bit):
            problems.append(f"edge {e} not permitted for {mode.key}")
        if i:
            f = edges[i - 1]
            if sh["v"][f] != sh["u"][e]:
                problems.append(f"edges {f}->{e} are not connected")
                continue
            n = sh["v"][f]
            for fw, tw, kind in rt["restr"].get(n, []):
                if fw == sh["way"][f] and ((kind == 0 and tw == sh["way"][e]) or (kind == 1 and tw != sh["way"][e])):
                    problems.append(f"turn restriction violated at node {n}")
            if e == sh["twin"][f] and len(rt["out"][n]) > 1:
                problems.append(f"U-turn at node {n}")
    return problems
