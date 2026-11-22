# B3 — Backend API

FastAPI app: `backend/cleanroute/api/app.py`. Interactive docs (OpenAPI) at `/docs` when the server runs.
Behind nginx the same paths are served under `/api/…`.

Conventions: WGS84 coordinates, ISO 8601 timestamps with timezone (UTC in responses), PM2.5 in
µg/m³, exposure in µg/m³·min. Every response that uses pollution data carries a `forecast` block with the
version used; a single response never mixes versions.

## Endpoints

| Method & path | Purpose |
|---|---|
| `POST /routes` | Fastest, Cleanest, Balanced for one trip |
| `POST /routes/departure` | Compare departure times within up to 6 h |
| `GET /pollution/map` | Forecast grid for the heatmap (`step` or `time`, optional `forecast_version`) |
| `POST /pollution/query` | PM2.5 at coordinates and times |
| `GET /pollution/status` | Active version, timestamps, steps, freshness, warnings, cache state |
| `GET /pollution/sensors` | Sensor locations, if the provider has them |
| `GET /meta` | Study area, modes, presets, assumptions, graph provenance |
| `GET /health`, `GET /health/ready` | Liveness (always 200, reports `degraded`) / readiness (503 until the graph is loaded) |
| `GET /metrics` | Prometheus text format |
| `POST /internal/forecast-updated` | Webhook for Core A (`X-Admin-Token`), triggers an immediate refresh |

## `POST /routes`

```json
{
  "origin": {"lat": 21.0287, "lon": 105.8522},
  "destination": {"lat": 21.0469, "lon": 105.8000},
  "mode": "motorcycle",                     // motorcycle | ebike | bicycle | walk
  "departure_time": "2026-10-20T10:10:00Z", // optional, default now, ≤ forecast horizon
  "strategies": ["fastest", "cleanest", "balanced"],  // optional
  "balance_weight": null,                   // optional 0..1, weight on time for Balanced
  "max_time_penalty_pct": 30,               // optional
  "forecast_version": null                  // optional, pin a cached version
}
```

Response (trimmed; real output from the demo graph with mock data):

```json
{
  "request": {"mode": "motorcycle", "departure_time": "2026-10-20T10:10:00Z", "...": "..."},
  "forecast": {"version": "mock-20261020T1000Z", "generated_at": "2026-10-20T10:02:00Z", "is_mock": true,
               "horizon_end": "2026-10-20T16:00:00Z",
               "freshness": {"level": "fresh", "age_min": 3.0, "pollution_recommendations_enabled": true, "warnings": ["..."]}},
  "snap": {"origin": {"lat": 21.0286, "lon": 105.8523, "distance_m": 17}, "destination": {"...": "..."}},
  "routes": [
    {"id": "r0", "strategies": ["fastest"], "distance_m": 7303, "duration_s": 1073,
     "exposure": 823.6, "exposure_unit": "ug/m3*min", "mean_pm25": 46.1, "exposure_uncertainty": 146.4,
     "vs_fastest": {"exposure_reduction_pct": 0.0, "time_penalty_pct": 0.0, "extra_time_s": 0, "extra_distance_m": 0,
                    "difference_exceeds_uncertainty": null},
     "reliability": {"low_confidence_share": 0.0, "no_data_share": 0.0, "beyond_forecast_horizon": false, "level": "ok"},
     "geometry": [[21.028603, 105.852325], "..."],
     "steps": [{"name": "…", "distance_m": 198, "duration_s": 32}, "..."],
     "segments": {"start_index": [0, 2, 3, "..."], "pm25": [46.2, 45.8, 45.5, "..."]}},
    {"id": "r1", "strategies": ["cleanest", "balanced"], "distance_m": 7265, "duration_s": 1082, "exposure": 740.0,
     "vs_fastest": {"exposure_reduction_pct": 10.1, "time_penalty_pct": 0.9, "extra_time_s": 9,
                    "difference_exceeds_uncertainty": false}, "...": "..."}
  ],
  "by_strategy": {"fastest": "r0", "cleanest": "r1", "balanced": "r1"},
  "all_identical": false,
  "balanced": {"method": "relative-sum", "candidates": 2, "pareto": 2, "max_time_penalty_pct": 30.0,
               "explanation": "Best of 2 non-dominated candidates by (time + exposure), both relative to the fastest route: 10.1% lower estimated exposure for 0.9% more time (limit 30% extra time). Here that is also the cleanest route."},
  "recommendation": {"strategy": "balanced", "confidence": "low",
                     "message": "The balanced route has about 10% lower estimated PM2.5 exposure than the fastest route for 1% more travel time. This is a forecast-based estimate, not the amount inhaled."},
  "warnings": [{"code": "DIFFERENCE_WITHIN_UNCERTAINTY", "level": "info", "message": "…"}],
  "assumptions": ["Travel times come from a static speed model … No live traffic data is used.", "…"],
  "computation_ms": 36.7,
  "cached": false
}
```

Identical routes are returned once, with all strategy labels (`strategies`), and `by_strategy` maps each
strategy to a route id. `segments.start_index[i]` is the index in `geometry` where segment *i* starts;
`segments.pm25[i]` is its forecast PM2.5 (for colouring the line).

**Fallback:** if no forecast is loaded or it is expired, the response still has the fastest route,
`recommendation.confidence = "none"` and a `PREDICTION_UNAVAILABLE` / `PREDICTION_EXPIRED` warning.

## `POST /routes/departure`

```json
{"origin": {...}, "destination": {...}, "mode": "ebike",
 "window_start": "2026-10-20T10:10:00Z", "window_end": "2026-10-20T12:10:00Z", "step_minutes": 60}
```

Returns `options[]` (each with `departure_time`, `fastest{duration_s, exposure, …}`,
`cleanest{…, same_path_as_fastest}`, `vs_first_option_pct`, `beyond_forecast_horizon`),
`recommended_index` and `recommendation{departure_time, exposure_reduction_pct,
difference_exceeds_uncertainty, confidence, message}`. Requires a fresh or stale forecast (503 otherwise).

## `GET /pollution/map?step=2`

```json
{"forecast_version": "mock-20261020T1000Z", "valid_time": "2026-10-20T11:00:00Z", "step": 2,
 "steps": ["2026-10-20T10:00:00Z", "..."], "unit": "ug/m3", "is_mock": true,
 "grid": {"lat0": 20.96625, "lon0": 105.76125, "dlat": 0.0025, "dlon": 0.0025, "nrows": 52, "ncols": 52,
          "bounds": [20.965, 105.76, 21.095, 105.89]},
 "row_order": "south_to_north", "values": [[48.6, 48.9, 49.1, "..."], "..."], "confidence": [[0.9, "..."], "..."],
 "low_confidence_threshold": 0.5, "value_range": [25.7, 79.0], "forecast": {"...": "..."}}
```

Rendered payloads are cached per (version, step).

## `POST /pollution/query`

Either `points: [{lat, lon, time}]` or `coordinates[] + timestamps[]` (same length → paired; one
timestamp → applied to all; anything else → 422). Answered from the cached grid with the agreed
interpolation (`method: "grid-interpolation"`) or, with `POINT_QUERY_MODE=remote`, by Core A for the
same version (falls back to the grid on failure). Up to 5,000 points per request.

```json
{"forecast_version": "mock-20261020T1000Z", "unit": "ug/m3", "method": "grid-interpolation",
 "predictions": [{"lat": 21.03, "lon": 105.81, "time": "2026-10-20T10:30:00Z", "pm25": 55.07, "uncertainty": 9.21, "status": "ok"}]}
```

`status` per point: `ok`, `no_data` (outside the grid) or `beyond_horizon`.

## Errors

All errors use one envelope:

```json
{"error": {"code": "OUTSIDE_STUDY_AREA", "message": "origin is outside the inner-Hanoi study area",
           "details": {"bbox": [20.975, 105.77, 21.085, 105.88], "origin": {"lat": 10.77, "lon": 106.7}}}}
```

| Code | HTTP | When |
|---|---|---|
| `INVALID_INPUT` | 422 | schema errors, unknown mode, timestamp without timezone, bad point pairing |
| `OUTSIDE_STUDY_AREA` | 400 | point outside the study box |
| `OUTSIDE_NETWORK` | 400 | nearest usable road for the mode is > 400 m away |
| `DEPARTURE_OUT_OF_RANGE` | 400 | departure in the past or beyond the horizon |
| `INVALID_STEP`, `INVALID_WINDOW`, `TOO_MANY_POINTS` | 400 | |
| `NO_ROUTE` | 404 | no legal route for this mode |
| `FORECAST_VERSION_UNAVAILABLE` | 409 | pinned version no longer cached (`details.current_version`) |
| `PREDICTION_UNAVAILABLE` | 503 | map/query/departure without a usable forecast |
| `GRAPH_NOT_LOADED` | 503 | backend started without a graph |
| `UNAUTHORIZED` | 401 | webhook without the right token |

## Warning codes

`PREDICTION_UNAVAILABLE`, `PREDICTION_STALE`, `PREDICTION_EXPIRED`, `SENSOR_DATA_STALE`,
`SENSORS_MISSING`, `SENSORS_PARTIAL`, `PROVIDER_STATUS`, `MOCK_DATA`, `ROUTE_LOW_CONFIDENCE`,
`DIFFERENCE_WITHIN_UNCERTAINTY`, `FAR_FROM_ROAD`, `BEYOND_HORIZON`, `POLLUTION_DISABLED`.
Each has `code`, `message` and optionally `level` (`info`; default is a warning).

## Caching and consistency

* Forecast store: versions validated and prepared off to the side, swapped atomically; last 3 kept.
* Per-version caches: edge PM2.5 for every step (computed once per version), rendered heatmaps.
* Route cache: LRU (512) keyed by version, mode, coordinates (5 decimals), departure minute and options.
  Cleared when a new version becomes active.
* Coordinate queries are grouped by time weights and interpolated in one vectorised call (batching).
