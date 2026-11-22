"""Structured logging, request timing and a tiny Prometheus-compatible metrics registry."""
from __future__ import annotations

import json
import logging
import sys
import threading
import time
import uuid
from collections import defaultdict

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

BUCKETS_MS = (5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        d = {"ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"), "level": record.levelname,
             "logger": record.name, "msg": record.getMessage()}
        for k in ("request_id", "method", "path", "status", "duration_ms", "client"):
            v = getattr(record, k, None)
            if v is not None:
                d[k] = v
        if record.exc_info:
            d["exc"] = self.formatException(record.exc_info)
        return json.dumps(d, ensure_ascii=False)


def setup_logging(level: str = "INFO", json_logs: bool = True) -> None:
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter() if json_logs else logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [h]
    root.setLevel(level)
    logging.getLogger("uvicorn.access").disabled = True


class Metrics:
    def __init__(self):
        self._lock = threading.Lock()
        self.counters: dict[tuple, float] = defaultdict(float)
        self.gauges: dict[tuple, float] = {}
        self.hist: dict[tuple, list] = {}

    def inc(self, name: str, value: float = 1.0, **labels):
        with self._lock:
            self.counters[(name, tuple(sorted(labels.items())))] += value

    def set(self, name: str, value: float, **labels):
        with self._lock:
            self.gauges[(name, tuple(sorted(labels.items())))] = value

    def observe(self, name: str, ms: float, **labels):
        key = (name, tuple(sorted(labels.items())))
        with self._lock:
            h = self.hist.setdefault(key, [[0] * len(BUCKETS_MS), 0.0, 0])
            for i, b in enumerate(BUCKETS_MS):
                if ms <= b:
                    h[0][i] += 1
            h[1] += ms
            h[2] += 1

    @staticmethod
    def _lbl(labels, extra=None) -> str:
        items = list(labels) + (list(extra) if extra else [])
        if not items:
            return ""
        return "{" + ",".join(f'{k}="{v}"' for k, v in items) + "}"

    def render(self) -> str:
        out = []
        with self._lock:
            for (name, labels), v in sorted(self.counters.items()):
                out.append(f"cleanroute_{name}{self._lbl(labels)} {v}")
            for (name, labels), v in sorted(self.gauges.items()):
                out.append(f"cleanroute_{name}{self._lbl(labels)} {v}")
            for (name, labels), (buckets, total, count) in sorted(self.hist.items()):
                for b, c in zip(BUCKETS_MS, buckets):
                    out.append(f"cleanroute_{name}_bucket{self._lbl(labels, [('le', b)])} {c}")
                out.append(f"cleanroute_{name}_bucket{self._lbl(labels, [('le', '+Inf')])} {count}")
                out.append(f"cleanroute_{name}_sum{self._lbl(labels)} {total}")
                out.append(f"cleanroute_{name}_count{self._lbl(labels)} {count}")
        return "\n".join(out) + "\n"


METRICS = Metrics()
access_log = logging.getLogger("cleanroute.access")


class RequestMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        t0 = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["x-request-id"] = rid
            return response
        finally:
            ms = (time.perf_counter() - t0) * 1000
            route = request.scope.get("route")
            path = getattr(route, "path", None) or "unmatched"
            METRICS.inc("http_requests_total", method=request.method, path=path, status=status)
            METRICS.observe("http_request_duration_ms", ms, path=path)
            if path not in ("/health", "/metrics"):
                access_log.info("request", extra={"request_id": rid, "method": request.method, "path": request.url.path,
                                                  "status": status, "duration_ms": round(ms, 1),
                                                  "client": request.client.host if request.client else None})
