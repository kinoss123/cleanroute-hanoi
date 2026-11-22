# B5 — Deployment and operation

## Components

```
browser ──► nginx (frontend image, :8080) ──/api──► backend (FastAPI + routing, :8000) ──► Core A prediction service
                  static React build                 graph.npz (read-only volume)          (or built-in mock)
```

## Run with Docker Compose

```bash
cp .env.example .env              # then edit
docker compose up -d --build      # http://localhost:8080
docker compose ps                 # both services should be "healthy"
docker compose logs -f backend    # JSON logs
```

Build the real Hanoi graph once (writes `backend/data/graph.npz`), then point the backend at it:

```bash
docker compose --profile tools run --rm graph-builder
sed -i 's|^GRAPH_PATH=.*|GRAPH_PATH=/app/data/graph.npz|' .env
docker compose up -d backend
```

Without Docker: see the Makefile (`make install`, `make graph`, `make run-backend`, `make run-frontend`).

## Configuration and secrets

All settings are environment variables, listed with defaults in `.env.example`.
Secrets:

* `PREDICTION_API_KEY` — key for Core A. Prefer `PREDICTION_API_KEY_FILE=/run/secrets/prediction_api_key`
  with a Docker/Kubernetes secret; the backend reads the file at start-up.
* `ADMIN_TOKEN` (or `ADMIN_TOKEN_FILE`) — shared with Core A for the webhook.

Neither is logged or returned by any endpoint. `.env` and `secrets/` are in `.gitignore`.
nginx does not expose `/api/internal/*` or `/api/metrics` to browsers; Core A should call the backend
on the internal network.

## Switching from mock to Core A

```env
PREDICTION_PROVIDER=http
PREDICTION_BASE_URL=http://core-a:9000
PREDICTION_API_KEY_FILE=/run/secrets/prediction_api_key
```

No code changes. To rehearse, run the reference service: `docker compose --profile integration up -d fake-core-a`
and set `PREDICTION_BASE_URL=http://fake-core-a:9000`.

## Forecast update workflow (handover B5)

| Step | Implementation |
|---|---|
| 1. Receive or detect a new version | Background poll of `/v1/status` every `REFRESH_INTERVAL_S` (300 s) + optional webhook `POST /internal/forecast-updated` |
| 2. Check metadata, timestamps, data state | `validate_bundle`: unit, steps, shapes, value range, finite share, `generated_at` not in the future |
| 3. Update grid/cache | All steps fetched, edge PM2.5 precomputed for the whole graph, off to the side |
| 4. Mark the new version usable | Atomic swap of the active version; previous 3 kept; route cache cleared |
| 5. One version per route request | Each request pins the active version at its start; every response states it |
| 6. Frontend gets the update | Status polled every 60 s; new routes and heatmaps use the new version, existing results offer a refresh |

If any step fails, the previous version stays active and the error is visible in `/health`
(`forecast.last_error`) and `/pollution/status`.

## When real-time data stops

| Situation | What users see |
|---|---|
| Core A unreachable / timing out | Last good forecast keeps being used; ages to *stale* (> 60 min, warning) then *expired* (> 180 min) |
| Forecast expired or none loaded | Fastest route only, "PM2.5 forecast unavailable or too old", departure comparison disabled |
| Sensors missing / observations old | Warning banner from `data_freshness` |
| Low-confidence area on a route | Route badge, recommendation marked *indicative* |
| Backend down | Frontend shows "Cannot reach the CleanRoute server" |

Thresholds are configurable (`STALE_AFTER_MIN`, `EXPIRED_AFTER_MIN`, `OBSERVATION_STALE_MIN`, `MIN_SENSOR_SHARE`).

## Monitoring

* `GET /health` — graph loaded, forecast version and freshness, last refresh error. `GET /health/ready` for readiness probes (used by the Docker healthcheck).
* `GET /metrics` — Prometheus text: `cleanroute_http_requests_total{method,path,status}`,
  `cleanroute_http_request_duration_ms` histogram, `cleanroute_route_compute_ms{mode}`,
  `cleanroute_forecast_refresh_total{status}`, `cleanroute_forecast_refresh_ms`,
  `cleanroute_forecast_age_minutes`, `cleanroute_forecast_pollution_enabled`, cache hits/misses, `cleanroute_api_errors_total{code}`.
  Suggested alerts: forecast age > 60 min; `pollution_enabled == 0`; 5xx rate > 1 %; p95 route time > 2 s.
* Logs: one JSON line per request (`request_id`, path, status, `duration_ms`), plus refresh results and
  stack traces for unhandled errors. `X-Request-Id` is passed through nginx and returned to the client.

## Scaling notes

One uvicorn worker per container: the forecast cache is in process memory and the compiled search
already runs Balanced candidates in parallel threads. To scale, run more backend containers behind
nginx; each polls Core A independently. Because each response states its version, two containers being
a few minutes apart on versions never produces a mixed response.

Memory (measured, steady state): about 0.74 GB RSS for an 83k-node / 334k-edge graph with 3 forecast
versions of 13 steps cached (~90 MB per version, ~220 MB for the graph and search arrays, the rest is
the Python/Numba runtime). Lower `keep_versions` or the number of steps if the host is small. Measure
again on the real Hanoi graph.

## Response-time test

```bash
cd backend && python scripts/loadtest.py --url http://localhost:8000 --requests 300 --concurrency 8
```

Results from this workspace are in `docs/test_report.md`.
