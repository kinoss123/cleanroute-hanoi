# Core A ↔ Core B integration contract (draft v1.0 for sign-off)

This turns Section IV of the handover document into concrete HTTP payloads. Core B's adapter
(`backend/cleanroute/prediction/http.py`) implements the client side. A working reference server
with mock data is in `backend/cleanroute/prediction/fake_core_a.py`; Core A can run it to see
exact payloads:

```bash
cd backend && uvicorn cleanroute.prediction.fake_core_a:app --port 9000
curl localhost:9000/v1/status
```

Anything marked **[TO AGREE]** still needs a decision from both sides.

## 1. Conventions

| Item | Rule |
|---|---|
| Coordinates | WGS84 (EPSG:4326), decimal degrees, `lat`/`lon` |
| Timestamps | ISO 8601 **with timezone**, UTC, e.g. `2026-10-20T10:00:00Z`. Naive timestamps are rejected |
| Display timezone | Asia/Ho_Chi_Minh (frontend only) |
| PM2.5 unit | `ug/m3` (µg/m³), field `unit` must equal `"ug/m3"` |
| Missing value | JSON `null` (never `NaN`, `-1` or `9999`) |
| Coverage | Grid must cover the study box `[20.975, 105.770, 21.085, 105.880]` (S, W, N, E), ideally with ≥ 1 cell margin |
| Horizon | 0–6 h after `base_time` |
| Auth | Header `X-API-Key: <key>` if Core A enables it. Key is passed to Core B as a secret, never in code |

## 2. Endpoints Core A provides

### `GET /v1/status` — newest forecast version

```json
{
  "forecast_version": "forecast_20261020T1000Z",
  "generated_at": "2026-10-20T10:02:00Z",
  "base_time": "2026-10-20T10:00:00Z",
  "steps": ["2026-10-20T10:00:00Z", "2026-10-20T10:30:00Z", "...", "2026-10-20T16:00:00Z"],
  "unit": "ug/m3",
  "grid": {"lat0": 20.96625, "lon0": 105.76125, "dlat": 0.0025, "dlon": 0.0025, "nrows": 52, "ncols": 52},
  "interpolation": "bilinear-on-cell-centres/linear-in-time",
  "source": "core-a-model-v3",
  "is_mock": false,
  "data_freshness": {"latest_observation_at": "2026-10-20T09:55:00Z", "sensors_active": 11, "sensors_expected": 12},
  "status": "ok",
  "notes": []
}
```

* `forecast_version`: unique, never reused, stable for the life of that forecast. Any string; we suggest `forecast_<base_time>`.
* `generated_at`: when the model run finished. Drives freshness (see §5).
* `base_time`: the "now" of the run (t = 0).
* `steps`: strictly increasing valid times. **[TO AGREE]** spacing (we assume 30 min; any spacing works, uniform is faster).
* `grid`: regular lat/lon grid. `(lat0, lon0)` is the **centre of the south-west cell** (row 0, col 0). Rows go south → north, columns west → east. **[TO AGREE]** resolution (mock uses 0.0025° ≈ 270 m).
* `status`: `ok` | `degraded` (e.g. many sensors missing; Core B will warn users).

### `GET /v1/grid?forecast_version=…&valid_time=…`

```json
{
  "forecast_version": "forecast_20261020T1000Z",
  "valid_time": "2026-10-20T10:30:00Z",
  "unit": "ug/m3",
  "values":      [[41.2, 41.9, null, ...], ...],
  "uncertainty": [[6.1, 6.2, null, ...], ...],
  "confidence":  [[0.9, 0.9, 0.0, ...], ...]
}
```

* `values`: `nrows` × `ncols`, row 0 = southernmost row. Required.
* `uncertainty`: optional, 1-sigma in µg/m³, same shape.
* `confidence`: optional, 0–1, same shape. Core B treats cells below `MIN_CONFIDENCE` (default 0.5) as "not reliable enough" and warns on routes that spend > 30 % of their time there. **[TO AGREE]** what Core A puts here (e.g. distance to nearest active sensor, cross-validation skill).
* Must return 404 for an unknown version or a time that is not in `steps`.
* The returned `forecast_version` must equal the requested one.

### `POST /v1/predict` — coordinate-based prediction

Request (each point carries its own time — this resolves the pairing question in Section IV.2):

```json
{"forecast_version": "forecast_20261020T1000Z",
 "points": [{"lat": 21.03, "lon": 105.81, "time": "2026-10-20T10:00:00Z"},
            {"lat": 21.02, "lon": 105.84, "time": "2026-10-20T10:10:00Z"}]}
```

Response:

```json
{"forecast_version": "forecast_20261020T1000Z", "unit": "ug/m3", "generated_at": "2026-10-20T10:02:00Z", "status": "ok",
 "predictions": [{"lat": 21.03, "lon": 105.81, "time": "2026-10-20T10:00:00Z", "pm25": 35.2, "uncertainty": 5.1},
                 {"lat": 21.02, "lon": 105.84, "time": "2026-10-20T10:10:00Z", "pm25": 39.7, "uncertainty": 5.4}]}
```

* `forecast_version: "latest"` is allowed; the response states the version used.
* Same order and length as the request. `pm25: null` if outside coverage.
* Routing does **not** call this per request (it uses the cached grid, §4), so latency is not critical. It is used by `POST /pollution/query` when `POINT_QUERY_MODE=remote`.

### `GET /v1/sensors` (optional)

`{"sensors": [{"id": "...", "lat": 21.03, "lon": 105.85, "status": "active"}]}` — shown on the map if available.

## 3. Optional push notification

When a new version is ready Core A may call Core B:

```
POST {core_b}/internal/forecast-updated
X-Admin-Token: <shared secret>
```

Core B then refreshes immediately instead of waiting for the next poll (default every 5 min).

## 4. Interpolation rule (must be identical on both sides)

If Core A computes coordinate predictions from its own grid, it must use this rule; otherwise
grid-based and coordinate-based answers will disagree.

* Spatial: bilinear between the four surrounding cell centres. Points up to half a cell outside the outermost
  centres are clamped to the edge; further out → `null`. `null` neighbours are dropped and the remaining
  weights renormalised; all four `null` → `null`.
* Temporal: linear between the two bracketing steps; clamp outside the step range.
* Reference implementation: `backend/cleanroute/prediction/grid.py` (unit-tested in `tests/test_prediction_integration.py::test_bilinear_rules`).

If Core A's coordinate predictions come from the model directly (not from the grid), set
`interpolation` in `/v1/status` to something else (e.g. `"model-direct"`); Core B will log a
warning and keep using the grid for routing, so routes and heatmap stay consistent.

## 5. Versioning and freshness rules

1. One route response, heatmap frame or departure comparison uses exactly one `forecast_version`. Core B pins the version at the start of each request.
2. A new version is fetched completely and validated before it is used (shape, unit, finite share ≥ 50 %, 0 ≤ PM2.5 ≤ 1000, steps increasing and matching the grids, `generated_at` not in the future). If validation fails, Core B keeps serving the previous version and records the error in `/health` and `/pollution/status`.
3. Core B keeps the last 3 versions so a client that pinned an older one keeps working; requests for an evicted version get `409 FORECAST_VERSION_UNAVAILABLE` with the current version in `details`.
4. Freshness (from `generated_at`, configurable): ≤ 60 min **fresh**; ≤ 180 min **stale** (warning); > 180 min or all steps in the past **expired** → Core B stops pollution-based recommendations and returns the fastest route only.
5. `data_freshness.latest_observation_at` older than 90 min → "sensor data stale" warning. `sensors_active / sensors_expected` < 0.6 → "sensors missing" warning.
6. Schema changes are announced before deployment; add fields freely, never rename or remove without a version bump of the path (`/v2/...`).

## 6. Error handling expected from Core A

| Situation | HTTP | Core B behaviour |
|---|---|---|
| Unknown version / step | 404 | refresh rejected, previous version kept |
| Bad API key | 401/403 | not retried, logged |
| Model server down | 5xx | retried twice with backoff, then previous version kept |
| Timeout (default 10 s per call) | – | as 5xx |

## 7. Integration tests both sides run

`backend/tests/test_prediction_integration.py` runs the real HTTP adapter against the reference
server, including auth failure, 5xx, wrong grid shape, version mismatch, timeout and stale forecasts.
Before switching to the real service, point the same tests at Core A's server (replace the fake app)
or run Core B with `PREDICTION_PROVIDER=http PREDICTION_BASE_URL=<core-a>` and check `/pollution/status`.

## 8. Open items **[TO AGREE]**

- [ ] Grid resolution and extent (affects heatmap size and spatial detail on short streets).
- [ ] Step spacing (30 min assumed) and whether t = 0 is a nowcast.
- [ ] Meaning and computation of `confidence`; units of `uncertainty`.
- [ ] Release cadence (5–15 min target) and whether Core A will call the webhook.
- [ ] Whether `/v1/predict` uses the grid (then the rule in §4) or the model directly.
- [ ] Hosting/URL of Core A's service and API key handover.
