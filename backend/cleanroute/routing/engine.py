"""Routing engine: Fastest / Cleanest / Balanced and departure-time comparison.

Independent of the web layer: give it a RoadGraph and (optionally) an
ActiveForecast and it returns plain dataclasses.
"""
from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from ..graph.model import RoadGraph
from ..graph.modes import Mode
from ..prediction.store import ActiveForecast
from .exposure import RouteEval, difference_is_meaningful, evaluate, reduction_pct, time_penalty_pct
from .search import NoRouteError, search

STRATEGIES = ("fastest", "cleanest", "balanced")
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="route")  # the compiled kernel releases the GIL
BALANCE_WEIGHTS = (0.25, 0.5, 0.75)  # weight on (normalised) time; 1 - a on exposure


class OutsideNetworkError(ValueError):
    pass


@dataclass
class Snap:
    node: int
    distance_m: float
    lat: float
    lon: float


@dataclass
class BalancedInfo:
    method: str
    weight_time: float | None
    candidates: int
    pareto: int
    max_time_penalty_pct: float
    explanation: str


@dataclass
class Plan:
    mode: Mode
    depart_epoch: float
    origin: Snap
    destination: Snap
    routes: dict[str, RouteEval]
    balanced: BalancedInfo | None
    pollution_enabled: bool
    notes: list[str] = field(default_factory=list)
    compute_ms: float = 0.0


@dataclass
class DepartureOption:
    depart_epoch: float
    fastest: RouteEval
    cleanest: RouteEval | None


class RoutingEngine:
    def __init__(self, graph: RoadGraph, max_snap_m: float = 400.0, min_confidence: float = 0.5):
        self.graph = graph
        self.max_snap_m = max_snap_m
        self.min_confidence = min_confidence

    # ------------------------------------------------------------ snapping
    def snap(self, mode: Mode, lat: float, lon: float) -> Snap:
        node, d = self.graph.nearest_node(mode, lat, lon)
        if d > self.max_snap_m:
            raise OutsideNetworkError(f"point ({lat:.5f}, {lon:.5f}) is {d:.0f} m from the nearest {mode.key} road "
                                      f"(limit {self.max_snap_m:.0f} m)")
        return Snap(node, d, float(self.graph.node_lat[node]), float(self.graph.node_lon[node]))

    # ------------------------------------------------------------- strategies
    def _eval(self, mode, edges, depart, fc):
        return evaluate(self.graph, mode, edges, depart, fc, self.min_confidence)

    def fastest(self, mode: Mode, s: int, t: int, depart: float, fc: ActiveForecast | None = None) -> RouteEval:
        r = search(self.graph, mode, s, t, depart, 1.0, 0.0)
        return self._eval(mode, r.edges, depart, fc)

    def cleanest(self, mode: Mode, s: int, t: int, depart: float, fc: ActiveForecast) -> RouteEval:
        r = search(self.graph, mode, s, t, depart, 1e-6, 1.0, fc)
        return self._eval(mode, r.edges, depart, fc)

    def weighted(self, mode: Mode, s: int, t: int, depart: float, fc: ActiveForecast,
                 a: float, t_ref: float, e_ref: float) -> RouteEval:
        a = min(max(a, 0.0), 1.0)
        wt = a / max(t_ref, 1e-9) + 1e-9
        we = (1 - a) / max(e_ref, 1e-9)
        r = search(self.graph, mode, s, t, depart, wt, we, fc)
        return self._eval(mode, r.edges, depart, fc)

    # ------------------------------------------------------------- balanced
    def balanced(self, mode, s, t, depart, fc, fast: RouteEval, clean: RouteEval,
                 weight_time: float | None = None, max_time_penalty_pct: float = 30.0) -> tuple[RouteEval, BalancedInfo]:
        """Balanced route.

        Both objectives are expressed relative to the fastest route, so they are
        unit-free:  tau = T / T_fastest,  eps = E / E_fastest.
        Candidates come from weighted searches  a * tau + (1 - a) * eps  for a in
        BALANCE_WEIGHTS (plus Fastest and Cleanest); dominated candidates are
        dropped. The default choice minimises tau + eps (1 % extra time is worth
        1 % less exposure) among candidates whose extra time is within
        max_time_penalty_pct. A user weight a replaces this with one search.
        """
        if fast.key == clean.key:
            return fast, BalancedInfo("identical", None, 1, 1, max_time_penalty_pct,
                                      "Fastest and cleanest routes are the same path, so there is no trade-off.")
        T_f, E_f = fast.duration_s, max(fast.exposure, 1e-9)
        if weight_time is not None:
            r = self.weighted(mode, s, t, depart, fc, weight_time, T_f, E_f)
            return r, BalancedInfo("user-weight", weight_time, 1, 1, max_time_penalty_pct,
                                   f"Minimises {weight_time:.2f} x (time / fastest time) + {1 - weight_time:.2f} x "
                                   "(exposure / fastest exposure), as requested.")
        pool: dict[tuple, tuple[float, RouteEval]] = {fast.key: (1.0, fast), clean.key: (0.0, clean)}
        results = _POOL.map(lambda a: (a, self.weighted(mode, s, t, depart, fc, a, T_f, E_f)), BALANCE_WEIGHTS)
        for a, r in results:
            pool.setdefault(r.key, (a, r))
        cands = list(pool.values())
        pareto = [(a, r) for a, r in cands if not any(
            (o.duration_s <= r.duration_s and o.exposure <= r.exposure) and
            (o.duration_s < r.duration_s or o.exposure < r.exposure) for _, o in cands)]
        allowed = [(a, r) for a, r in pareto if (time_penalty_pct(T_f, r.duration_s) or 0) <= max_time_penalty_pct + 1e-9]
        if not allowed:
            allowed = [(1.0, fast)]

        def score(r: RouteEval) -> float:
            return r.duration_s / T_f + r.exposure / E_f

        a, best = min(allowed, key=lambda ar: (score(ar[1]), ar[1].duration_s))
        tp = time_penalty_pct(T_f, best.duration_s) or 0.0
        er = reduction_pct(E_f, best.exposure) or 0.0
        if best.key == fast.key:
            why = ("No candidate saved more exposure (in %) than it added travel time (in %) within the "
                   f"{max_time_penalty_pct:.0f}% extra-time limit, so the balanced route is the fastest route.")
        else:
            why = (f"Best of {len(pareto)} non-dominated candidates by (time + exposure), both relative to the fastest "
                   f"route: {er:.1f}% lower estimated exposure for {tp:.1f}% more time "
                   f"(limit {max_time_penalty_pct:.0f}% extra time).")
            if best.key == clean.key:
                why += " Here that is also the cleanest route."
        return best, BalancedInfo("relative-sum", a, len(cands), len(pareto), max_time_penalty_pct, why)

    # ------------------------------------------------------------------ plan
    def plan(self, mode: Mode, origin: tuple[float, float], destination: tuple[float, float], depart: float,
             fc: ActiveForecast | None, pollution_enabled: bool = True, strategies=STRATEGIES,
             weight_time: float | None = None, max_time_penalty_pct: float = 30.0) -> Plan:
        t0 = time.perf_counter()
        so = self.snap(mode, *origin)
        sd = self.snap(mode, *destination)
        use_fc = fc if pollution_enabled else None
        routes: dict[str, RouteEval] = {}
        notes: list[str] = []
        fast = self.fastest(mode, so.node, sd.node, depart, use_fc)
        routes["fastest"] = fast
        binfo = None
        if use_fc is None:
            notes.append("Pollution-aware strategies are unavailable; only the fastest route was computed.")
        elif "cleanest" in strategies or "balanced" in strategies:
            clean = self.cleanest(mode, so.node, sd.node, depart, use_fc)
            if clean.exposure is not None and fast.exposure is not None and clean.exposure > fast.exposure:
                clean = fast  # numerical safety: never report a "cleanest" worse than fastest
            if "cleanest" in strategies:
                routes["cleanest"] = clean
            if "balanced" in strategies:
                bal, binfo = self.balanced(mode, so.node, sd.node, depart, use_fc, fast, clean,
                                           weight_time, max_time_penalty_pct)
                routes["balanced"] = bal
        return Plan(mode, depart, so, sd, routes, binfo, use_fc is not None, notes,
                    (time.perf_counter() - t0) * 1000)

    # ------------------------------------------------------- departure time
    def departure_options(self, mode: Mode, origin, destination, departs: list[float], fc: ActiveForecast) -> tuple[Snap, Snap, list[DepartureOption]]:
        so = self.snap(mode, *origin)
        sd = self.snap(mode, *destination)
        base = search(self.graph, mode, so.node, sd.node, departs[0], 1.0, 0.0).edges  # static: same path for all

        def one(d):
            fast = self._eval(mode, base, d, fc)
            clean = self.cleanest(mode, so.node, sd.node, d, fc)
            if clean.exposure > fast.exposure:
                clean = fast
            return DepartureOption(d, fast, clean)
        return so, sd, list(_POOL.map(one, departs))


__all__ = ["RoutingEngine", "Plan", "Snap", "OutsideNetworkError", "NoRouteError", "STRATEGIES",
           "difference_is_meaningful"]
