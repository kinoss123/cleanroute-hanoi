"""Exposure calculation module.

E_R = sum_i C_i * T_i   [ug/m3 * min]

C_i is the predicted ambient PM2.5 on segment i at the time the traveller is
expected to pass the segment's middle; T_i is the segment travel time in
minutes. This is an *estimated ambient exposure proxy*, not an inhaled dose:
it ignores breathing rate, in-vehicle/helmet effects, near-road gradients
below the grid resolution and the error of the forecast itself.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..graph.model import RoadGraph
from ..graph.modes import Mode
from ..prediction.store import ActiveForecast


@dataclass
class RouteEval:
    edges: list[int]
    distance_m: float
    duration_s: float
    exposure: float | None = None          # ug/m3*min
    mean_pm25: float | None = None         # time-weighted, ug/m3
    exposure_uncertainty: float | None = None  # ug/m3*min, assumes errors fully correlated along the route
    low_confidence_share: float = 0.0      # share of travel time on low-confidence or no-data segments
    nodata_share: float = 0.0
    beyond_horizon: bool = False
    segment_pm: list[float] = field(default_factory=list)
    segment_time: list[float] = field(default_factory=list)

    @property
    def key(self) -> tuple[int, ...]:
        return tuple(self.edges)


def evaluate(graph: RoadGraph, mode: Mode, edges: list[int], depart_epoch: float,
             fc: ActiveForecast | None, min_confidence: float = 0.5) -> RouteEval:
    idx = np.asarray(edges, dtype=np.int64)
    times = graph.runtime(mode)["time_np"][idx].tolist()
    dist = float(graph.edge_len[idx].astype(np.float64).sum()) if len(idx) else 0.0
    dur = sum(times)
    ev = RouteEval(edges=list(edges), distance_m=dist, duration_s=dur, segment_time=times)
    if fc is None or not edges:
        if fc is not None:
            ev.exposure, ev.mean_pm25, ev.exposure_uncertainty = 0.0, None, 0.0
        return ev
    t = depart_epoch
    E = U = 0.0
    low = nod = 0.0
    beyond = False
    pms = []
    for e, dt in zip(edges, times):
        pm, unc, conf, nodata, bey = fc.edge_attrs_at(e, t + dt / 2)
        E += pm * dt / 60.0
        U += unc * dt / 60.0
        if conf < min_confidence or nodata:
            low += dt
        if nodata:
            nod += dt
        beyond |= bey
        pms.append(round(pm, 1))
        t += dt
    ev.exposure = E
    ev.mean_pm25 = E / (dur / 60.0) if dur > 0 else None
    ev.exposure_uncertainty = U
    ev.low_confidence_share = low / dur if dur > 0 else 0.0
    ev.nodata_share = nod / dur if dur > 0 else 0.0
    ev.beyond_horizon = beyond
    ev.segment_pm = pms
    return ev


def reduction_pct(e_fast: float | None, e_alt: float | None) -> float | None:
    if e_fast is None or e_alt is None or e_fast <= 0:
        return None
    return (e_fast - e_alt) / e_fast * 100.0


def time_penalty_pct(t_fast: float, t_alt: float) -> float | None:
    if t_fast <= 0:
        return None
    return (t_alt - t_fast) / t_fast * 100.0


def difference_is_meaningful(a: RouteEval, b: RouteEval) -> bool:
    """Is the exposure difference larger than the combined forecast uncertainty?

    Heuristic, documented in docs/B2_routing.md: route uncertainty U = sum sigma_i T_i
    (fully correlated along a route), routes treated as independent.
    """
    if a.exposure is None or b.exposure is None:
        return False
    ua = a.exposure_uncertainty or 0.0
    ub = b.exposure_uncertainty or 0.0
    return abs(a.exposure - b.exposure) > math.sqrt(ua * ua + ub * ub)
