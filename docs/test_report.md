# Core B test report and known limitations

Date: 18 Nov 2026. Machine: 2 vCPU Linux VM, Python 3.13, Node 22.

**Read this first.** The build machine had no access to OpenStreetMap download servers or to
Core A, so every number below comes from **synthetic road networks** (generated OSM files,
labelled `SYNTHETIC`) and the **mock pollution field**. They show that the code is correct and fast
enough. They say nothing about real Hanoi streets or real PM2.5. The Hanoi run is a single command
sequence (end of this page) once internet access is available.

## 1. Automated tests

| Suite | Tests | Result | Covers |
|---|---:|---|---|
| `tests/test_graph_build.py` | 30 | pass | tag rules for 16 combinations, one-way, contraflow, bans, footways, motorway/private exclusion, turn restriction with exemption, roundabout direction, islands, signal delay, deterministic build, save/load |
| `tests/test_routing.py` | 12 | pass | Σ C·T formula and units, time-of-passage evaluation, identical routes, hotspot avoidance, strategy invariants on 25 random trips, Balanced time limit and score, user weight, no-forecast fallback, outside-network error, departure options, compiled kernel = reference implementation |
| `tests/test_api.py` | 12 | pass | all endpoints, response shape, version consistency, cache, invalid input (bad mode, naive timestamp, outside area, departure beyond horizon), heatmap version pinning and 409, both point-query forms, grid vs coordinate consistency, expired forecast → fastest only, webhook auth and version switch, metrics |
| `tests/test_prediction_integration.py` | 11 | pass | real HTTP adapter against the reference Core A service: round trip, auth failure, 5xx / wrong shape / version mismatch keep the previous version, timeout, stale forecast, value validation, unchanged version not reloaded, bounded version cache, interpolation rules |
| `frontend/src/lib/format.test.js` | 4 | pass | Hanoi-time display and input, formatting, colour scale |
| Frontend production build | – | pass | `vite build`, 326 kB JS (102 kB gzip) |

Run: `make test` (or `cd backend && pytest -q`, `cd frontend && npx vitest run && npm run build`).

End-to-end check: backend + built frontend driven by headless Chrome (pick places, compare routes,
colour by PM2.5, departure comparison, mobile layout). No JavaScript errors; only the map-tile
requests failed because the tile server was unreachable. Screenshots in `docs/B4_frontend.md`.

## 2. Routing benchmark (synthetic graph, mock forecast)

Graph: synthetic city over the study box, 83,192 nodes / 334,188 directed edges (roughly the size
expected for inner Hanoi), one-way streets, a motorbike-banned elevated road, footway shortcuts and
210 turn restrictions. 1,000 seeded OD pairs, 1–8 km straight-line (walking ≤ 3 km → 201 pairs).
Full output: `docs/reports/benchmark_synthetic83k_summary.md`.

| Mode | Strategy | Median time (min) | Exposure reduction vs Fastest, mean / median / p90 | Time penalty, mean / median / p90 | Same as Fastest |
|---|---|---:|---|---|---:|
| motorbike | cleanest | 14.9 | 2.3 % / 1.0 % / 6.9 % | 0.6 % / 0.4 % / 1.5 % | 25 % |
| motorbike | balanced | 14.9 | 2.2 % / 0.9 % / 6.7 % | 0.4 % / 0.2 % / 1.1 % | 33 % |
| e-bike | cleanest | 18.4 | 2.0 % / 0.7 % / 5.9 % | 0.8 % / 0.4 % / 2.4 % | 27 % |
| bicycle | cleanest | 26.5 | 2.3 % / 1.0 % / 6.7 % | 0.7 % / 0.4 % / 1.6 % | 23 % |
| walk | cleanest | 32.6 | 0.4 % / 0 % / 1.3 % | 0.3 % / 0 % / 1.1 % | 50 % |

* **Validity:** 0 invalid routes out of 9,603 (every route re-checked for mode permissions, connectivity,
  turn restrictions and U-turns). 0 routing errors.
* **Compute time per full plan** (snap, fastest, cleanest, 3 balanced candidates, evaluation), single request:
  median 54–56 ms, p95 166 ms, max 337 ms for vehicles; walking median 10 ms.
* The small reductions are a property of the mock field (smooth, hotspots ~1 km wide) and the regular
  synthetic grid. Real streets and a real forecast will give different numbers, in either direction.

## 3. Response-time test (synthetic graph, mock forecast)

`scripts/loadtest.py`, 300 requests, 8 concurrent clients, backend with 1 worker on 2 vCPU
(`docs/reports/loadtest_synthetic83k.json`):

| Endpoint | n | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| `POST /routes` | 204 | 178 ms | 875 ms | 1,139 ms |
| `GET /pollution/map` | 63 | 42 ms | 109 ms | 124 ms |
| `POST /pollution/query` (50 points) | 33 | 36 ms | 80 ms | 139 ms |

Throughput 36 requests/s, no unexpected errors (3 × 400 for random points that fell off the network,
which is the intended response). Latency under load is CPU-bound: 8 clients share 2 cores.

## 4. Graph build and memory

* 83k-node synthetic graph: build 4.4 s, load 0.13 s, forecast version preparation (13 steps, edge PM2.5
  for every edge) 3.6 s in the background thread.
* Steady-state memory with 3 versions cached: ~0.74 GB RSS (see `B5_deployment.md`).
* Validation reports: `docs/reports/graph_validation_*.md`.

## 5. Known limitations

1. **No real OSM data yet in this package.** The included `demo_synthetic_graph.npz` is fake streets.
   Build the Hanoi graph before any demo that shows real routes.
2. **Static speeds.** Travel times come from a class-based speed model, not live traffic. The UI and
   API say so. Calibration against measured trips is still to do.
3. **OSM rules are not ground truth.** Time-conditional restrictions (weekend walking streets) and
   via-way turn restrictions are ignored; `osm_checks.json` expectations must be verified by the team.
4. **Exposure is a proxy.** Σ C·T on predicted ambient PM2.5. It does not include breathing rate,
   helmet/mask effects or sub-grid near-road gradients, and it inherits the forecast error.
5. **Uncertainty test is conservative** (treats route errors as independent), so many differences are
   reported as "within forecast uncertainty". Revisit once Core A defines its uncertainty output.
6. **Cleanest search** is exact for the static case and a close approximation for time-varying fields;
   reported exposure is always recomputed exactly.
7. **Snapping** goes to the nearest node of the mode's main network, without an access leg; points
   more than 150 m away get a warning, more than 400 m an error.
8. **Docker images** could not be built here (registry blocked). The Dockerfiles use only standard
   base images and the same commands that were run and tested directly; `docker compose config`
   validates.
9. **Map tiles** use the public OSM tile server by default; switch provider for a public deployment.

## 6. To do with internet access (about 15 minutes)

```bash
cd backend
python -m cleanroute.graph.osm_download --out data/hanoi_inner.osm
python -m cleanroute.graph.build --osm data/hanoi_inner.osm --out data/graph.npz --note "OSM Overpass $(date +%F)"
python -m cleanroute.graph.validate --graph data/graph.npz --out reports/graph_validation.md
GRAPH_PATH=data/graph.npz python scripts/benchmark.py --pairs 1000 --out reports/benchmark
```

Then review the validation report (motorbike bans, one-way counts, islands), fix `osm_checks.json`,
and replace sections 2–4 above with the real numbers.
