"""CleanRoute backend API (FastAPI).

Run locally:
    uvicorn cleanroute.api.app:app --reload
"""
from __future__ import annotations

import asyncio
import logging
import math
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
from fastapi import FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse

from .. import __version__
from ..config import Settings, make_provider
from ..geo import INNER_HANOI
from ..graph.model import RoadGraph
from ..graph.modes import Mode
from ..prediction.base import UNIT, PredictionProvider, iso, utcnow
from ..prediction.store import ActiveForecast, ForecastStore
from ..routing.engine import OutsideNetworkError, RoutingEngine
from ..routing.exposure import RouteEval, difference_is_meaningful, reduction_pct, time_penalty_pct
from ..routing.search import NoRouteError, warmup
from .observability import METRICS, RequestMiddleware, setup_logging
from .schemas import DepartureRequest, PointQuery, RouteRequest

log = logging.getLogger("cleanroute.api")

DISPLAY_TZ = "Asia/Ho_Chi_Minh"
ASSUMPTIONS = [
    "Travel times come from a static speed model per road class and travel mode. No live traffic data is used.",
    "Exposure is an estimated ambient PM2.5 exposure proxy: sum of predicted concentration x time on each segment "
    "(ug/m3*min). It is not the amount of PM2.5 actually inhaled.",
    "PM2.5 on a segment is taken from the forecast grid at the time the traveller is expected to pass it.",
    "OpenStreetMap traffic rules (one-way streets, bans, turn restrictions) may be incomplete or out of date.",
]
PRESETS = [  # approximate coordinates, for quick testing in the UI
    {"name": "Hoan Kiem Lake", "lat": 21.0287, "lon": 105.8522},
    {"name": "Hanoi Railway Station", "lat": 21.0245, "lon": 105.8412},
    {"name": "Temple of Literature", "lat": 21.0275, "lon": 105.8355},
    {"name": "Ho Chi Minh Mausoleum", "lat": 21.0368, "lon": 105.8346},
    {"name": "Tran Quoc Pagoda (West Lake)", "lat": 21.0480, "lon": 105.8368},
    {"name": "USTH (18 Hoang Quoc Viet)", "lat": 21.0469, "lon": 105.8000},
    {"name": "Hanoi University of Science and Technology", "lat": 21.0049, "lon": 105.8433},
    {"name": "Keangnam Landmark 72", "lat": 21.0170, "lon": 105.7838},
    {"name": "Royal City", "lat": 21.0027, "lon": 105.8150},
    {"name": "Times City", "lat": 20.9953, "lon": 105.8683},
]


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        self.status, self.code, self.message, self.details = status, code, message, details or {}


class LRU:
    def __init__(self, size: int):
        self.size = size
        self._d: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, key):
        with self._lock:
            if key in self._d:
                self._d.move_to_end(key)
                self.hits += 1
                return self._d[key]
            self.misses += 1
            return None

    def put(self, key, value):
        with self._lock:
            self._d[key] = value
            self._d.move_to_end(key)
            while len(self._d) > self.size:
                self._d.popitem(last=False)

    def clear(self):
        with self._lock:
            self._d.clear()


class State:
    def __init__(self, settings: Settings, graph: RoadGraph | None, provider: PredictionProvider, clock):
        self.settings = settings
        self.graph = graph
        self.engine = RoutingEngine(graph, settings.max_snap_m, settings.min_confidence) if graph else None
        self.store = ForecastStore(provider, graph, settings.freshness_policy(), clock=clock)
        self.provider = provider
        self.clock = clock
        self.started_at = time.time()
        self.route_cache = LRU(settings.route_cache_size)
        self.sensor_cache: tuple[float, list] = (0.0, [])
        self.graph_error: str | None = None


# ----------------------------------------------------------------------------- helpers
def _r(x, nd=1):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    return round(float(x), nd)


def _steps(graph: RoadGraph, edges: list[int], ev: RouteEval) -> list[dict]:
    out: list[dict] = []
    for e, dt in zip(edges, ev.segment_time):
        name = graph.edge_name_str(e) or f"({graph.highway(e)})"
        if out and out[-1]["name"] == name:
            out[-1]["distance_m"] += float(graph.edge_len[e])
            out[-1]["duration_s"] += dt
        else:
            out.append({"name": name, "distance_m": float(graph.edge_len[e]), "duration_s": dt})
    for s in out:
        s["distance_m"] = round(s["distance_m"])
        s["duration_s"] = round(s["duration_s"])
    return out


def _route_json(st: State, rid: str, labels: list[str], ev: RouteEval, fast: RouteEval, include_segments: bool) -> dict:
    g = st.graph
    geom: list[list[float]] = []
    seg_index: list[int] = []
    for e in ev.edges:
        pts = g.edge_geometry(e)
        if geom:
            pts = pts[1:]
        seg_index.append(len(geom))
        geom.extend(pts)
    if not geom:
        geom = []
    d = {
        "id": rid,
        "strategies": labels,
        "distance_m": round(ev.distance_m),
        "duration_s": round(ev.duration_s),
        "exposure": _r(ev.exposure, 1),
        "exposure_unit": "ug/m3*min",
        "mean_pm25": _r(ev.mean_pm25, 1),
        "exposure_uncertainty": _r(ev.exposure_uncertainty, 1),
        "vs_fastest": {
            "exposure_reduction_pct": _r(reduction_pct(fast.exposure, ev.exposure), 1),
            "time_penalty_pct": _r(time_penalty_pct(fast.duration_s, ev.duration_s), 1),
            "extra_time_s": round(ev.duration_s - fast.duration_s),
            "extra_distance_m": round(ev.distance_m - fast.distance_m),
            "difference_exceeds_uncertainty": difference_is_meaningful(fast, ev) if ev.key != fast.key else None,
        },
        "reliability": {
            "low_confidence_share": _r(ev.low_confidence_share, 3),
            "no_data_share": _r(ev.nodata_share, 3),
            "beyond_forecast_horizon": ev.beyond_horizon,
            "level": "low" if ev.low_confidence_share > st.settings.low_conf_route_share or ev.beyond_horizon else "ok",
        },
        "geometry": geom,
        "steps": _steps(g, ev.edges, ev),
    }
    if include_segments and ev.segment_pm:
        d["segments"] = {"start_index": seg_index, "pm25": ev.segment_pm}
    return d


def _forecast_json(st: State, fc: ActiveForecast | None) -> dict:
    fr = st.store.freshness(fc)
    if fc is None:
        return {"version": None, "freshness": fr.to_dict(), "is_mock": st.provider.is_mock}
    return {"version": fc.version, "generated_at": iso(fc.meta.generated_at), "base_time": iso(fc.meta.base_time),
            "source": fc.meta.source, "is_mock": fc.meta.is_mock, "horizon_end": iso(fc.meta.steps[-1]),
            "freshness": fr.to_dict()}


def _pick_forecast(st: State, version: str | None) -> ActiveForecast | None:
    if version not in (None, "", "latest"):
        fc = st.store.get(version)
        if fc is None:
            cur = st.store.snapshot()
            raise ApiError(409, "FORECAST_VERSION_UNAVAILABLE",
                           f"forecast version {version!r} is no longer cached",
                           {"current_version": cur.version if cur else None, "cached": st.store.versions()})
        return fc
    return st.store.snapshot()


def _need_graph(st: State):
    if st.graph is None:
        raise ApiError(503, "GRAPH_NOT_LOADED", f"road graph is not loaded: {st.graph_error}")


def _check_area(o, d):
    for name, p in (("origin", o), ("destination", d)):
        if not INNER_HANOI.contains(p.lat, p.lon, margin_deg=0.003):
            raise ApiError(400, "OUTSIDE_STUDY_AREA", f"{name} is outside the inner-Hanoi study area",
                           {"bbox": INNER_HANOI.as_list(), name: {"lat": p.lat, "lon": p.lon}})


def _departure(st: State, t: datetime | None, fc: ActiveForecast | None) -> datetime:
    now = st.clock()
    t = now if t is None else t
    if t < now - timedelta(minutes=15):
        raise ApiError(400, "DEPARTURE_OUT_OF_RANGE", "departure time is in the past")
    limit = now + timedelta(hours=6, minutes=1)
    if fc is not None:
        limit = min(limit, fc.meta.steps[-1] + timedelta(minutes=1))
    if t > limit:
        raise ApiError(400, "DEPARTURE_OUT_OF_RANGE", "departure time is beyond the forecast horizon",
                       {"latest_allowed": iso(limit)})
    return t


# ----------------------------------------------------------------------------- app
def create_app(settings: Settings | None = None, graph: RoadGraph | None = None,
               provider: PredictionProvider | None = None, start_refresher: bool = True, clock=utcnow) -> FastAPI:
    settings = settings or Settings.from_env()
    setup_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        st: State = app.state.cr
        task = None
        if st.graph is not None:
            await asyncio.to_thread(warmup, st.graph)
        await asyncio.to_thread(_refresh, st)
        if start_refresher:
            task = asyncio.create_task(_refresher(st))
        yield
        if task:
            task.cancel()

    app = FastAPI(title="CleanRoute API", version=__version__, lifespan=lifespan,
                  description="PM2.5-aware routing for inner Hanoi. See docs/B3_api.md.")
    g = graph
    graph_error = None
    if g is None:
        try:
            g = RoadGraph.load(settings.graph_path)
        except Exception as exc:  # noqa: BLE001 - start degraded, report in /health
            graph_error = str(exc)
            log.error("could not load graph %s: %s", settings.graph_path, exc)
    st = State(settings, g, provider or make_provider(settings), clock)
    st.graph_error = graph_error
    app.state.cr = st
    app.add_middleware(RequestMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST"],
                       allow_headers=["*"], expose_headers=["x-request-id"])

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        METRICS.inc("api_errors_total", code=exc.code)
        return JSONResponse(status_code=exc.status, content={"error": {"code": exc.code, "message": exc.message, "details": exc.details}})

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        METRICS.inc("api_errors_total", code="INVALID_INPUT")
        errs = [{"loc": list(e.get("loc", [])), "msg": e.get("msg")} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"error": {"code": "INVALID_INPUT", "message": "invalid request", "details": {"errors": errs}}})

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        METRICS.inc("api_errors_total", code="INTERNAL")
        return JSONResponse(status_code=500, content={"error": {"code": "INTERNAL", "message": "internal server error"}})

    # ------------------------------------------------------------------ health / meta
    @app.get("/health", tags=["system"])
    def health():
        fc = st.store.snapshot()
        fr = st.store.freshness(fc)
        ok = st.graph is not None
        return {"status": "ok" if ok and fr.level in ("fresh", "stale") else "degraded",
                "version": __version__,
                "uptime_s": round(time.time() - st.started_at),
                "graph": {"loaded": ok, "error": st.graph_error,
                          "nodes": st.graph.n_nodes if ok else None, "edges": st.graph.n_edges if ok else None},
                "forecast": {"version": fc.version if fc else None, "freshness": fr.level,
                             "last_error": st.store.last_error}}

    @app.get("/health/ready", tags=["system"])
    def ready():
        if st.graph is None:
            raise ApiError(503, "NOT_READY", "road graph not loaded")
        return {"ready": True}

    @app.get("/metrics", tags=["system"], response_class=PlainTextResponse)
    def metrics():
        fc = st.store.snapshot()
        fr = st.store.freshness(fc)
        METRICS.set("forecast_age_minutes", fr.age_min if fr.age_min is not None else -1)
        METRICS.set("forecast_pollution_enabled", 1 if fr.pollution_enabled else 0)
        METRICS.set("route_cache_hits", st.route_cache.hits)
        METRICS.set("route_cache_misses", st.route_cache.misses)
        METRICS.set("forecast_refresh_failures", st.store.refresh_failures)
        return METRICS.render()

    @app.get("/meta", tags=["system"])
    def meta():
        gm = st.graph.meta if st.graph else {}
        return {"study_area": {"bbox": INNER_HANOI.as_list(), "center": INNER_HANOI.center},
                "display_timezone": DISPLAY_TZ, "modes": [m.key for m in Mode],
                "strategies": ["fastest", "cleanest", "balanced"],
                "defaults": {"max_time_penalty_pct": settings.max_time_penalty_pct, "low_confidence_threshold": settings.min_confidence},
                "graph": {k: gm.get(k) for k in ("built_at", "source_file", "source_note", "rules_version", "n_nodes", "n_edges")},
                "presets": PRESETS, "assumptions": ASSUMPTIONS, "api_version": __version__}

    # ------------------------------------------------------------------ pollution
    @app.get("/pollution/status", tags=["pollution"])
    def pollution_status():
        return st.store.status()

    @app.get("/pollution/map", tags=["pollution"])
    def pollution_map(step: int | None = Query(None, ge=0), time_: datetime | None = Query(None, alias="time"),
                      forecast_version: str | None = None, include_uncertainty: bool = False):
        fc = _pick_forecast(st, forecast_version)
        if fc is None:
            raise ApiError(503, "PREDICTION_UNAVAILABLE", "no forecast loaded", {"last_error": st.store.last_error})
        if step is None:
            step = fc.nearest_step(time_ or st.clock())
        if step >= len(fc.meta.steps):
            raise ApiError(400, "INVALID_STEP", f"step must be < {len(fc.meta.steps)}")
        key = ("map", step, include_uncertainty)
        cached = fc._cache.get(key)
        if cached is None:
            f = fc.bundle.fields[step]
            vals = np.round(f.values.astype(np.float64), 1)
            finite = vals[np.isfinite(vals)]
            cached = {
                "forecast_version": fc.version, "valid_time": iso(f.valid_time), "step": step,
                "steps": [iso(t) for t in fc.meta.steps], "unit": UNIT, "is_mock": fc.meta.is_mock,
                "grid": fc.meta.grid.to_dict(), "row_order": "south_to_north",
                "values": [[None if not math.isfinite(v) else v for v in row] for row in vals.tolist()],
                "confidence": None if f.confidence is None else np.round(f.confidence.astype(np.float64), 2).tolist(),
                "low_confidence_threshold": settings.min_confidence,
                "value_range": [_r(finite.min()), _r(finite.max())] if finite.size else [None, None],
            }
            if include_uncertainty and f.uncertainty is not None:
                cached["uncertainty"] = np.round(f.uncertainty.astype(np.float64), 1).tolist()
            fc._cache[key] = cached
        return {**cached, "forecast": _forecast_json(st, fc)}

    @app.post("/pollution/query", tags=["pollution"])
    def pollution_query(q: PointQuery):
        pairs = q.pairs()
        if len(pairs) > settings.max_query_points:
            raise ApiError(400, "TOO_MANY_POINTS", f"at most {settings.max_query_points} points per request")
        fc = _pick_forecast(st, q.forecast_version)
        if fc is None:
            raise ApiError(503, "PREDICTION_UNAVAILABLE", "no forecast loaded")
        method = "grid-interpolation"
        preds = None
        if settings.point_query_mode == "remote":
            try:
                remote = st.provider.predict_points(fc.version, pairs)
                preds = [(p["pm25"], p.get("uncertainty"), False) for p in remote]
                method = "remote"
            except Exception as exc:  # noqa: BLE001 - fall back to the cached grid of the same version
                log.warning("remote point query failed, using grid: %s", exc)
        if preds is None:
            pm, unc, beyond = fc.points([p[0] for p in pairs], [p[1] for p in pairs], [p[2] for p in pairs])
            preds = list(zip(pm.tolist(), unc.tolist(), beyond.tolist()))
        out = []
        for (lat, lon, t), (v, u, b) in zip(pairs, preds):
            out.append({"lat": lat, "lon": lon, "time": iso(t), "pm25": _r(v, 2), "uncertainty": _r(u, 2),
                        "status": "no_data" if _r(v) is None else ("beyond_horizon" if b else "ok")})
        return {"forecast_version": fc.version, "unit": UNIT, "method": method, "interpolation": fc.meta.interpolation,
                "generated_at": iso(fc.meta.generated_at), "is_mock": fc.meta.is_mock, "predictions": out,
                "status": "ok", "forecast": _forecast_json(st, fc)}

    @app.get("/pollution/sensors", tags=["pollution"])
    def sensors():
        ts, data = st.sensor_cache
        if time.time() - ts > 60:
            try:
                data = st.provider.sensors()
            except Exception:  # noqa: BLE001
                data = []
            st.sensor_cache = (time.time(), data)
        return {"sensors": data, "is_mock": st.provider.is_mock}

    # ------------------------------------------------------------------ routing
    @app.post("/routes", tags=["routing"])
    def routes(req: RouteRequest):
        _need_graph(st)
        _check_area(req.origin, req.destination)
        fc = _pick_forecast(st, req.forecast_version)
        fr = st.store.freshness(fc)
        depart = _departure(st, req.departure_time, fc)
        mode = Mode.parse(req.mode)
        max_pen = req.max_time_penalty_pct if req.max_time_penalty_pct is not None else settings.max_time_penalty_pct
        key = (fc.version if fc else None, fr.pollution_enabled, mode, round(req.origin.lat, 5), round(req.origin.lon, 5),
               round(req.destination.lat, 5), round(req.destination.lon, 5), int(depart.timestamp() // 60),
               tuple(req.strategies), req.balance_weight, max_pen, req.include_segments)
        plan = st.route_cache.get(key)
        hit = plan is not None
        if not hit:
            plan = _compute_plan(req, mode, depart, fc, fr, max_pen)
            st.route_cache.put(key, plan)
        return _plan_response(req, mode, depart, fc, fr, plan, hit)

    def _compute_plan(req, mode, depart, fc, fr, max_pen):
        try:
            plan = st.engine.plan(mode, (req.origin.lat, req.origin.lon), (req.destination.lat, req.destination.lon),
                                  depart.timestamp(), fc, fr.pollution_enabled, tuple(req.strategies),
                                  req.balance_weight, max_pen)
        except OutsideNetworkError as exc:
            raise ApiError(400, "OUTSIDE_NETWORK", str(exc))
        except NoRouteError as exc:
            raise ApiError(404, "NO_ROUTE", f"no {mode.key} route found between these points", {"reason": str(exc)})
        METRICS.observe("route_compute_ms", plan.compute_ms, mode=mode.key)
        return plan

    def _plan_response(req, mode, depart, fc, fr, plan, hit):
        fast = plan.routes["fastest"]
        groups: OrderedDict = OrderedDict()
        for strat, ev in plan.routes.items():
            groups.setdefault(ev.key, (ev, []))[1].append(strat)
        routes_out, by_strategy = [], {}
        for i, (ev, labels) in enumerate(groups.values()):
            rid = f"r{i}"
            routes_out.append(_route_json(st, rid, labels, ev, fast, req.include_segments))
            for lab in labels:
                by_strategy[lab] = rid
        warnings = list(fr.warnings)
        warnings += [{"code": "POLLUTION_DISABLED", "message": n} for n in plan.notes]
        if plan.origin.distance_m > 150 or plan.destination.distance_m > 150:
            warnings.append({"code": "FAR_FROM_ROAD", "level": "info",
                             "message": "Origin or destination is more than 150 m from the nearest usable road."})
        rec = _recommendation(st, plan, fr, warnings)
        body = {
            "request": {"mode": mode.key, "departure_time": iso(depart), "origin": req.origin.model_dump(),
                        "destination": req.destination.model_dump()},
            "forecast": _forecast_json(st, fc),
            "snap": {"origin": {"lat": plan.origin.lat, "lon": plan.origin.lon, "distance_m": round(plan.origin.distance_m)},
                     "destination": {"lat": plan.destination.lat, "lon": plan.destination.lon,
                                     "distance_m": round(plan.destination.distance_m)}},
            "routes": routes_out,
            "by_strategy": by_strategy,
            "all_identical": len(routes_out) == 1 and len(plan.routes) > 1,
            "balanced": None if plan.balanced is None else plan.balanced.__dict__,
            "recommendation": rec,
            "warnings": warnings,
            "assumptions": ASSUMPTIONS,
            "computation_ms": round(plan.compute_ms, 1),
            "cached": hit,
        }
        return body

    @app.post("/routes/departure", tags=["routing"])
    def departure(req: DepartureRequest):
        _need_graph(st)
        _check_area(req.origin, req.destination)
        fc = _pick_forecast(st, req.forecast_version)
        fr = st.store.freshness(fc)
        if fc is None or not fr.pollution_enabled:
            raise ApiError(503, "PREDICTION_UNAVAILABLE", "departure-time comparison needs a valid PM2.5 forecast",
                           {"freshness": fr.to_dict()})
        start = _departure(st, req.window_start, fc)
        horizon_end = fc.meta.steps[-1]
        end = req.window_end or (start + timedelta(hours=3))
        end = min(end, horizon_end, start + timedelta(hours=6))
        if end < start:
            raise ApiError(400, "INVALID_WINDOW", "window_end is before window_start")
        departs = []
        t = start
        while t <= end + timedelta(seconds=1) and len(departs) < 37:
            departs.append(t.timestamp())
            t += timedelta(minutes=req.step_minutes)
        mode = Mode.parse(req.mode)
        t0 = time.perf_counter()
        try:
            so, sd, opts = st.engine.departure_options(mode, (req.origin.lat, req.origin.lon),
                                                       (req.destination.lat, req.destination.lon), departs, fc)
        except OutsideNetworkError as exc:
            raise ApiError(400, "OUTSIDE_NETWORK", str(exc))
        except NoRouteError as exc:
            raise ApiError(404, "NO_ROUTE", str(exc))
        first = opts[0]
        best_i = min(range(len(opts)), key=lambda i: opts[i].cleanest.exposure)
        best = opts[best_i]
        out = []
        for i, o in enumerate(opts):
            out.append({
                "departure_time": iso(datetime.fromtimestamp(o.depart_epoch, tz=start.tzinfo)),
                "fastest": {"duration_s": round(o.fastest.duration_s), "exposure": _r(o.fastest.exposure),
                            "mean_pm25": _r(o.fastest.mean_pm25), "distance_m": round(o.fastest.distance_m)},
                "cleanest": {"duration_s": round(o.cleanest.duration_s), "exposure": _r(o.cleanest.exposure),
                             "mean_pm25": _r(o.cleanest.mean_pm25), "distance_m": round(o.cleanest.distance_m),
                             "same_path_as_fastest": o.cleanest.key == o.fastest.key},
                "vs_first_option_pct": _r(reduction_pct(first.cleanest.exposure, o.cleanest.exposure), 1),
                "beyond_forecast_horizon": o.cleanest.beyond_horizon or o.fastest.beyond_horizon,
                "low_confidence_share": _r(o.cleanest.low_confidence_share, 3),
            })
        meaningful = difference_is_meaningful(first.cleanest, best.cleanest) if best_i else False
        red = reduction_pct(first.cleanest.exposure, best.cleanest.exposure) or 0.0
        if best_i == 0:
            msg = "Leaving at the start of the window gives the lowest estimated exposure among the options compared."
        else:
            hhmm = lambda e: datetime.fromtimestamp(e, ZoneInfo(DISPLAY_TZ)).strftime("%H:%M")  # noqa: E731
            msg = (f"Leaving at {hhmm(best.depart_epoch)} instead of {hhmm(first.depart_epoch)} gives about {red:.0f}% "
                   "lower estimated exposure on the cleanest route.")
            if not meaningful:
                msg += " The difference is within the forecast uncertainty, so treat it as indicative only."
        warnings = list(fr.warnings)
        if any(o["beyond_forecast_horizon"] for o in out):
            warnings.append({"code": "BEYOND_HORIZON", "message": "Some trips end after the last forecast step; the last step was used."})
        return {"forecast": _forecast_json(st, fc), "mode": mode.key, "strategy": "cleanest", "options": out,
                "recommended_index": best_i,
                "recommendation": {"departure_time": out[best_i]["departure_time"], "exposure_reduction_pct": _r(red),
                                   "difference_exceeds_uncertainty": meaningful,
                                   "confidence": "normal" if meaningful and fr.level == "fresh" else "low", "message": msg},
                "warnings": warnings, "computation_ms": round((time.perf_counter() - t0) * 1000, 1)}

    # ------------------------------------------------------------------ admin
    @app.post("/internal/forecast-updated", tags=["system"])
    def forecast_updated(x_admin_token: str | None = Header(None)):
        """Webhook for Core A: 'a new version is out'. Triggers an immediate refresh."""
        tok = settings_admin_token()
        if not tok or x_admin_token != tok:
            raise ApiError(401, "UNAUTHORIZED", "missing or invalid X-Admin-Token")
        res = _refresh(st)
        return res

    return app


def settings_admin_token() -> str | None:
    import os
    from pathlib import Path
    p = os.environ.get("ADMIN_TOKEN_FILE")
    if p and Path(p).exists():
        return Path(p).read_text().strip()
    return os.environ.get("ADMIN_TOKEN") or None


def _recommendation(st: State, plan, fr, warnings: list[dict]) -> dict:
    if not plan.pollution_enabled:
        return {"strategy": "fastest", "confidence": "none",
                "message": "PM2.5 forecast is unavailable or too old, so no pollution-based recommendation is made."}
    fast = plan.routes["fastest"]
    clean = plan.routes.get("cleanest")
    bal = plan.routes.get("balanced")
    alt = bal if bal is not None and bal.key != fast.key else clean
    if alt is None or alt.key == fast.key:
        return {"strategy": "fastest", "confidence": "normal" if fr.level == "fresh" else "low",
                "message": "The fastest route is also the lowest-exposure route found."}
    red = reduction_pct(fast.exposure, alt.exposure) or 0.0
    tp = time_penalty_pct(fast.duration_s, alt.duration_s) or 0.0
    meaningful = difference_is_meaningful(fast, alt)
    low_conf = alt.low_confidence_share > st.settings.low_conf_route_share
    strat = "balanced" if alt is bal else "cleanest"
    conf = "normal"
    msg = (f"The {strat} route has about {red:.0f}% lower estimated PM2.5 exposure than the fastest route "
           f"for {tp:.0f}% more travel time. This is a forecast-based estimate, not the amount inhaled.")
    if not meaningful:
        conf = "low"
        warnings.append({"code": "DIFFERENCE_WITHIN_UNCERTAINTY", "level": "info",
                         "message": "The exposure difference between routes is smaller than the forecast uncertainty."})
    if low_conf:
        conf = "low"
        warnings.append({"code": "ROUTE_LOW_CONFIDENCE", "message":
                         f"{alt.low_confidence_share:.0%} of the {strat} route passes through areas where the forecast "
                         "is not reliable enough."})
    if fr.level != "fresh":
        conf = "low"
    return {"strategy": strat, "confidence": conf, "message": msg}


def _refresh(st: State) -> dict:
    t0 = time.perf_counter()
    res = st.store.refresh()
    METRICS.inc("forecast_refresh_total", status=res.get("status"))
    METRICS.observe("forecast_refresh_ms", (time.perf_counter() - t0) * 1000)
    if res.get("status") == "updated":
        st.route_cache.clear()
    return res


async def _refresher(st: State):
    while True:
        await asyncio.sleep(st.settings.refresh_interval_s)
        try:
            await asyncio.to_thread(_refresh, st)
        except Exception:  # noqa: BLE001
            log.exception("forecast refresh crashed")


class _LazyApp:
    """`uvicorn cleanroute.api.app:app` builds the app on first use so importing this module is cheap."""
    _app = None

    async def __call__(self, scope, receive, send):
        if _LazyApp._app is None:
            _LazyApp._app = create_app()
        await _LazyApp._app(scope, receive, send)


app = _LazyApp()
