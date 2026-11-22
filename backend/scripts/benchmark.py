"""Routing benchmark (Task B2.5).

    python scripts/benchmark.py --graph data/graph.npz --pairs 1000 --modes motorcycle,ebike --out reports/benchmark

Samples origin-destination pairs inside the study area (seeded, so the set is
reproducible), computes Fastest / Cleanest / Balanced for each mode and writes
    <out>.csv          one row per (pair, mode, strategy)
    <out>_summary.json aggregate statistics
    <out>_summary.md   the same as a table for the report

Exposure figures are reductions of *estimated* exposure on the *predicted*
PM2.5 field of the forecast version recorded in the summary. They say nothing
about measured or inhaled exposure. With the mock provider they say nothing
about Hanoi at all; they only show that the engine works.
"""
from __future__ import annotations

import argparse
import csv
import json
import platform
import random
import statistics
import sys
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cleanroute.config import Settings, make_provider  # noqa: E402
from cleanroute.geo import haversine_m  # noqa: E402
from cleanroute.graph.model import RoadGraph  # noqa: E402
from cleanroute.graph.modes import Mode  # noqa: E402
from cleanroute.prediction.base import iso  # noqa: E402
from cleanroute.prediction.store import ForecastStore  # noqa: E402
from cleanroute.routing.engine import OutsideNetworkError, RoutingEngine  # noqa: E402
from cleanroute.routing.exposure import reduction_pct, time_penalty_pct  # noqa: E402
from cleanroute.routing.search import NoRouteError, check_route, warmup  # noqa: E402


def sample_pairs(g: RoadGraph, n: int, min_km: float, max_km: float, seed: int) -> list[tuple[int, int]]:
    rnd = random.Random(seed)
    common = (g.node_main & Mode.MOTORCYCLE.bit) > 0
    common &= (g.node_main & Mode.WALK.bit) > 0
    nodes = [int(i) for i in common.nonzero()[0]]
    pairs = []
    tries = 0
    while len(pairs) < n and tries < n * 200:
        tries += 1
        a, b = rnd.choice(nodes), rnd.choice(nodes)
        d = haversine_m(g.node_lat[a], g.node_lon[a], g.node_lat[b], g.node_lon[b]) / 1000
        if min_km <= d <= max_km:
            pairs.append((a, b))
    return pairs


def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    k = min(len(s) - 1, max(0, int(round(q / 100 * (len(s) - 1)))))
    return s[k]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--graph", default=None)
    ap.add_argument("--pairs", type=int, default=500)
    ap.add_argument("--modes", default="motorcycle,ebike,bicycle,walk")
    ap.add_argument("--min-km", type=float, default=1.0)
    ap.add_argument("--max-km", type=float, default=8.0)
    ap.add_argument("--walk-max-km", type=float, default=3.0, help="walking pairs longer than this are skipped")
    ap.add_argument("--depart-offset-min", type=float, default=0.0, help="departure = forecast base time + offset")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--out", default="reports/benchmark")
    args = ap.parse_args(argv)

    settings = Settings.from_env()
    g = RoadGraph.load(args.graph or settings.graph_path)
    store = ForecastStore(make_provider(settings), g, settings.freshness_policy())
    res = store.refresh()
    fc = store.snapshot()
    if fc is None:
        print(f"no forecast available: {res}", file=sys.stderr)
        return 2
    warmup(g)
    engine = RoutingEngine(g, settings.max_snap_m, settings.min_confidence)
    depart = (fc.meta.base_time + timedelta(minutes=args.depart_offset_min)).timestamp()
    pairs = sample_pairs(g, args.pairs, args.min_km, args.max_km, args.seed)
    modes = [Mode.parse(m) for m in args.modes.split(",")]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    t_start = time.perf_counter()
    for i, (a, b) in enumerate(pairs):
        crow = haversine_m(g.node_lat[a], g.node_lon[a], g.node_lat[b], g.node_lon[b])
        for mode in modes:
            if mode == Mode.WALK and crow / 1000 > args.walk_max_km:
                continue
            o = (float(g.node_lat[a]), float(g.node_lon[a]))
            d = (float(g.node_lat[b]), float(g.node_lon[b]))
            try:
                p = engine.plan(mode, o, d, depart, fc)
            except (NoRouteError, OutsideNetworkError) as exc:
                rows.append({"pair": i, "mode": mode.key, "strategy": "error", "error": str(exc)})
                continue
            f = p.routes["fastest"]
            for strat, r in p.routes.items():
                rows.append({
                    "pair": i, "mode": mode.key, "strategy": strat, "crow_km": round(crow / 1000, 3),
                    "distance_m": round(r.distance_m, 1), "duration_s": round(r.duration_s, 1),
                    "exposure": round(r.exposure, 2), "mean_pm25": round(r.mean_pm25 or 0, 2),
                    "exposure_reduction_pct": round(reduction_pct(f.exposure, r.exposure) or 0, 3),
                    "time_penalty_pct": round(time_penalty_pct(f.duration_s, r.duration_s) or 0, 3),
                    "extra_time_s": round(r.duration_s - f.duration_s, 1),
                    "same_as_fastest": r.key == f.key,
                    "valid": not check_route(g, mode, r.edges),
                    "compute_ms": round(p.compute_ms, 1),
                    "low_conf_share": round(r.low_confidence_share, 3),
                })
        if (i + 1) % 50 == 0:
            print(f"{i + 1}/{len(pairs)} pairs ({time.perf_counter() - t_start:.0f}s)", flush=True)

    fields = ["pair", "mode", "strategy", "crow_km", "distance_m", "duration_s", "exposure", "mean_pm25",
              "exposure_reduction_pct", "time_penalty_pct", "extra_time_s", "same_as_fastest", "valid",
              "compute_ms", "low_conf_share", "error"]
    with open(out.with_suffix(".csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    summary = {
        "graph": {k: g.meta.get(k) for k in ("source_file", "source_sha256", "source_note", "built_at", "n_nodes", "n_edges", "rules_version")},
        "forecast": {"version": fc.version, "source": fc.meta.source, "is_mock": fc.meta.is_mock,
                     "generated_at": iso(fc.meta.generated_at)},
        "departure": iso(fc.meta.steps[0] + timedelta(minutes=args.depart_offset_min)),
        "pairs_requested": args.pairs, "pairs_sampled": len(pairs), "seed": args.seed,
        "distance_band_km": [args.min_km, args.max_km],
        "machine": {"python": platform.python_version(), "platform": platform.platform(), "processor": platform.processor()},
        "by_mode": {},
        "disclaimer": "Reductions in ESTIMATED exposure on a PREDICTED field; not measured or inhaled exposure."
                      + (" Forecast is MOCK data: numbers do not describe Hanoi." if fc.meta.is_mock else ""),
    }
    for mode in modes:
        mr = [r for r in rows if r["mode"] == mode.key and r["strategy"] != "error"]
        errors = sum(1 for r in rows if r["mode"] == mode.key and r["strategy"] == "error")
        ms = [r["compute_ms"] for r in mr if r["strategy"] == "fastest"]
        entry = {"routes_ok": len(ms), "errors": errors,
                 "invalid_routes": sum(1 for r in mr if not r["valid"]),
                 "compute_ms": {"median": pct(ms, 50), "p95": pct(ms, 95), "max": max(ms) if ms else None}}
        for strat in ("fastest", "cleanest", "balanced"):
            sr = [r for r in mr if r["strategy"] == strat]
            if not sr:
                continue
            red = [r["exposure_reduction_pct"] for r in sr]
            tp = [r["time_penalty_pct"] for r in sr]
            entry[strat] = {
                "n": len(sr),
                "median_distance_km": round(statistics.median(r["distance_m"] for r in sr) / 1000, 2),
                "median_duration_min": round(statistics.median(r["duration_s"] for r in sr) / 60, 2),
                "median_exposure": round(statistics.median(r["exposure"] for r in sr), 1),
                "exposure_reduction_pct": {"mean": round(statistics.mean(red), 2), "median": round(statistics.median(red), 2),
                                           "p90": round(pct(red, 90), 2)},
                "time_penalty_pct": {"mean": round(statistics.mean(tp), 2), "median": round(statistics.median(tp), 2),
                                     "p90": round(pct(tp, 90), 2)},
                "share_identical_to_fastest": round(sum(r["same_as_fastest"] for r in sr) / len(sr), 3),
            }
        summary["by_mode"][mode.key] = entry
    out.with_name(out.name + "_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    md = [f"# Routing benchmark", "", f"> {summary['disclaimer']}", "",
          f"- Graph: `{summary['graph']['source_file']}` ({g.n_nodes:,} nodes, {g.n_edges:,} edges), note: {summary['graph']['source_note']}",
          f"- Forecast: `{fc.version}` (source {fc.meta.source}), departure {summary['departure']}",
          f"- OD pairs: {len(pairs)} (straight-line {args.min_km}-{args.max_km} km, seed {args.seed}); walking capped at {args.walk_max_km} km",
          f"- Machine: Python {platform.python_version()} on {platform.platform()}", "",
          "| Mode | Strategy | n | Median dist (km) | Median time (min) | Exposure reduction mean / median / p90 (%) | Time penalty mean / median / p90 (%) | Same as fastest | Invalid |",
          "|---|---|---:|---:|---:|---|---|---:|---:|"]
    for mode, e in summary["by_mode"].items():
        for strat in ("fastest", "cleanest", "balanced"):
            s = e.get(strat)
            if not s:
                continue
            r, t = s["exposure_reduction_pct"], s["time_penalty_pct"]
            md.append(f"| {mode} | {strat} | {s['n']} | {s['median_distance_km']} | {s['median_duration_min']} | "
                      f"{r['mean']} / {r['median']} / {r['p90']} | {t['mean']} / {t['median']} / {t['p90']} | "
                      f"{s['share_identical_to_fastest']:.0%} | {e['invalid_routes']} |")
    md += ["", "| Mode | Plans | Errors | Compute ms median | p95 | max |", "|---|---:|---:|---:|---:|---:|"]
    for mode, e in summary["by_mode"].items():
        c = e["compute_ms"]
        md.append(f"| {mode} | {e['routes_ok']} | {e['errors']} | {c['median']} | {c['p95']} | {c['max']} |")
    md.append("")
    md.append("Compute time = full plan (snap + fastest + cleanest + 3 balanced candidates + evaluation), single request.")
    out.with_name(out.name + "_summary.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    sys.exit(main())
