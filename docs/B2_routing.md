# B2 — Routing engine

Code: `backend/cleanroute/routing/` — independent of the web layer (give it a graph and optionally a forecast).

## Search

Edge-based A* (state = directed edge), so turn restrictions and the U-turn ban are exact. The hot
loop is compiled with Numba (`search.py::_kernel`); a pure-Python reference implementation with the
same semantics is kept and a test checks both give identical costs. Generalised cost of entering edge
*e* at time *t*:

```
dt_e   = travel time of e for the mode (s)
C_e(t) = forecast PM2.5 on e at t + dt_e/2   (bilinear in space, linear in time)
cost_e = w_time · dt_e + w_exp · C_e(t) · dt_e / 60
```

The arrival time is carried along each label, so every segment is evaluated at the moment the
traveller is expected to pass it, not at the departure time (`test_exposure_uses_time_of_passage`).
A* heuristic: straight-line distance at the mode's top speed (× cleanest-possible PM2.5 for exposure),
which is admissible.

| Strategy | Weights | Notes |
|---|---|---|
| Fastest | w_time = 1, w_exp = 0 | `T_R = Σ T_i`, exact |
| Cleanest | w_time = 1e-6 (tie-break), w_exp = 1 | `E_R = Σ C_i T_i` [µg/m³·min] |
| Balanced | candidates from a · T/T_fastest + (1 − a) · E/E_fastest, a ∈ {0.25, 0.5, 0.75} | see below |

Label-setting on a time-dependent cost is exact for Fastest. For exposure it is a close approximation
(PM2.5 changes over 30–60 min, a segment takes seconds); the reported exposure of every returned
route is always recomputed exactly by `exposure.evaluate`.

## Balanced: how the trade-off is chosen

Both objectives are made unit-free relative to the fastest route: τ = T / T_fastest, ε = E / E_fastest.

1. Candidates: Fastest, Cleanest and three weighted searches (a = 0.25, 0.5, 0.75), run in parallel.
2. Drop dominated candidates (another one is no slower and no dirtier).
3. Drop candidates with more than `max_time_penalty_pct` extra time (default 30 %).
4. Pick the minimum of τ + ε, i.e. one percent of extra time is accepted for at least one percent less
   estimated exposure.

The response explains the choice in plain words, e.g. *"Best of 2 non-dominated candidates by
(time + exposure), both relative to the fastest route: 10.1 % lower estimated exposure for 0.9 % more
time (limit 30 % extra time)."* Clients can override with `balance_weight` (a single search with that
a) and `max_time_penalty_pct`.

## Departure-time comparison

`RoutingEngine.departure_options` evaluates departures every `step_minutes` inside a window of up to
6 h (capped at the last forecast step). Travel times are static, so the fastest path is the same for
every departure; its exposure is re-evaluated at each time and the cleanest route is searched again
for each departure. The API recommends the departure with the lowest cleanest-route exposure and says
whether the gain exceeds the forecast uncertainty.

## Uncertainty and how results are worded

Route uncertainty U = Σ σ_i T_i (σ = forecast 1-sigma; errors assumed fully correlated along a route).
A difference between two routes is called meaningful only if |E_a − E_b| > √(U_a² + U_b²). This is
deliberately conservative (it ignores that errors on nearby routes are positively correlated, which
would shrink the uncertainty of the difference). When it fails, the UI shows
"Difference within forecast uncertainty" and the recommendation is marked *indicative*.

All outputs talk about *estimated ambient exposure on the predicted field*. Nothing in the engine or
the UI claims a reduction in inhaled dose or a health benefit.

## Benchmark (B2.5)

```bash
cd backend
GRAPH_PATH=data/graph.npz python scripts/benchmark.py --pairs 1000 --out reports/benchmark
```

* OD pairs: seeded random sample of nodes reachable by every mode, straight-line 1–8 km
  (walking capped at 3 km). Same seed → same pairs.
* Per pair and mode: time, distance, exposure, exposure reduction and time penalty vs Fastest
  (formulas from the handover), extra time, share identical to Fastest, compute time, and an
  independent validity check of every route (permissions, connectivity, turn restrictions, U-turns).
* Outputs: per-route CSV, JSON summary and a Markdown table. The forecast version, graph hash and
  machine are recorded in the summary.

Results from this workspace are in `docs/test_report.md`. They were produced on a **synthetic** road
network with the **mock** pollution field, so they demonstrate correctness and speed only; the
exposure numbers say nothing about Hanoi. Re-run on the real graph with Core A's forecast for the report.
