"""Graph validation report: topology, per-mode connectivity and an OSM review list.

    python -m cleanroute.graph.validate --graph data/graph.npz --out reports/graph_validation.md

OSM data is not assumed to be correct for Hanoi traffic rules. This script
prints the places that most often go wrong so a person can check them against
reality (street view, local knowledge) before results are trusted:
  * named roads where motorcycles are forbidden (elevated roads, footways, ...)
  * one-way streets, roundabouts and turn restrictions counts
  * small disconnected islands per mode (often broken tagging)
  * the checks listed in data/osm_checks.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from .model import RoadGraph
from .modes import ALL_MODES, HIGHWAY_CLASSES, Mode

DEFAULT_CHECKS = Path(__file__).resolve().parents[2] / "data" / "osm_checks.json"


def _named_edges(g: RoadGraph, needle: str) -> list[int]:
    needle = needle.lower()
    idx = {i for i, n in enumerate(g.names) if needle in n.lower()}
    return [e for e in range(g.n_edges) if int(g.edge_name[e]) in idx]


def run_checks(g: RoadGraph, checks: list[dict]) -> list[dict]:
    results = []
    for c in checks:
        mode = Mode.parse(c["mode"])
        edges = _named_edges(g, c["name_contains"])
        if c.get("highway"):
            edges = [e for e in edges if g.highway(e) in c["highway"]]
        allowed = [e for e in edges if int(g.edge_modes[e]) & mode.bit]
        excluded = [n for n in g.meta.get("excluded_named_ways", {}) if c["name_contains"].lower() in n.lower()]
        if not edges and excluded and c["expect"] == "forbidden":
            status = "OK (way excluded: closed to all modes)"
        elif not edges:
            status = "NOT_FOUND"
        elif c["expect"] == "forbidden":
            status = "OK" if not allowed else "FAIL"
        else:
            status = "OK" if allowed else "FAIL"
        results.append({**c, "edges_found": len(edges), "edges_allowed": len(allowed), "status": status})
    return results


def report(g: RoadGraph, checks: list[dict] | None = None) -> tuple[str, dict]:
    m = g.meta
    lines = ["# Road graph validation report", ""]
    src = m.get("source_note") or ""
    if "SYNTHETIC" in src.upper():
        lines += ["> **SYNTHETIC GRAPH** - not real roads. Results below only test the pipeline.", ""]
    lines += [f"- Source file: `{m.get('source_file')}` (sha256 `{str(m.get('source_sha256'))[:16]}...`)",
              f"- Built: {m.get('built_at')}, rules version {m.get('rules_version')}",
              f"- Bounding box: {m.get('bbox')}",
              f"- Nodes: {g.n_nodes:,}  Directed edges: {g.n_edges:,}  Ways: {m.get('n_ways', 0):,}",
              f"- Traffic signal nodes: {m.get('n_signals', 0):,}",
              f"- Turn restrictions applied: {m.get('n_restrictions', 0):,} "
              f"(via-way restrictions not supported: {m.get('n_restrictions_unsupported_via_way', 0)})", ""]

    lines += ["## Per-mode network", "", "| Mode | Edges | Length (km) | SCC count | Largest SCC (nodes) | Nodes outside largest SCC |",
              "|---|---:|---:|---:|---:|---:|"]
    summary = {"modes": {}}
    for mode in ALL_MODES:
        mask = (g.edge_modes & mode.bit) > 0
        comp = m.get("components", {}).get(mode.key, {})
        outside = comp.get("nodes_with_edges", 0) - comp.get("largest_nodes", 0)
        km = float(g.edge_len[mask].sum()) / 1000
        lines.append(f"| {mode.key} | {int(mask.sum()):,} | {km:,.1f} | {comp.get('components', 0):,} | "
                     f"{comp.get('largest_nodes', 0):,} | {outside:,} |")
        summary["modes"][mode.key] = {"edges": int(mask.sum()), "km": round(km, 1), **comp}
    lines.append("")

    # one-way edges for motorcycles: edges without a twin that motorcycles may use in reverse
    moto = Mode.MOTORCYCLE.bit
    oneway_moto = sum(1 for e in range(g.n_edges)
                      if g.edge_modes[e] & moto and (g.edge_twin[e] < 0 or not g.edge_modes[g.edge_twin[e]] & moto))
    contraflow = sum(1 for e in range(g.n_edges)
                     if g.edge_modes[e] & Mode.BICYCLE.bit and not g.edge_modes[e] & moto
                     and g.edge_twin[e] >= 0 and g.edge_modes[g.edge_twin[e]] & moto)
    lines += ["## One-way handling", "", f"- Directed edges one-way for motorcycles: {oneway_moto:,}",
              f"- Edges where bicycles may ride against motorcycle one-way: {contraflow:,}", ""]

    cls = Counter(HIGHWAY_CLASSES[c] for c in g.edge_cls.tolist())
    lines += ["## Road classes (directed edges)", "", "| highway | edges |", "|---|---:|"]
    lines += [f"| {k} | {v:,} |" for k, v in cls.most_common()]
    lines.append("")

    banned = defaultdict(float)
    for e in range(g.n_edges):
        if not g.edge_modes[e] & moto and g.highway(e) not in ("footway", "path", "steps", "pedestrian", "cycleway", "corridor"):
            banned[g.edge_name_str(e) or f"(unnamed {g.highway(e)})"] += float(g.edge_len[e])
    lines += ["## Review list: vehicle roads closed to motorcycles", "",
              "Check each against reality; these usually come from `motorcycle=no` tags.", "",
              "| Road | Length (m, both directions) |", "|---|---:|"]
    lines += [f"| {k} | {v:,.0f} |" for k, v in sorted(banned.items(), key=lambda kv: -kv[1])[:40]]
    lines.append("")

    excl = g.meta.get("excluded_named_ways", {})
    lines += ["## Named ways excluded entirely (closed to all four modes)", "",
              f"{g.meta.get('n_ways_excluded_no_access', 0):,} ways had no permitted mode. Named examples: "
              + (", ".join(list(excl)[:30]) if excl else "none"), ""]
    long_edges = np.argsort(-g.edge_len)[:10]
    lines += ["## Longest edges (possible missing intersections)", "", "| Edge | Road | highway | Length (m) |", "|---:|---|---|---:|"]
    lines += [f"| {int(e)} | {g.edge_name_str(int(e)) or '-'} | {g.highway(int(e))} | {float(g.edge_len[e]):,.0f} |" for e in long_edges]
    lines.append("")

    if checks:
        res = run_checks(g, checks)
        summary["checks"] = res
        lines += ["## Explicit checks (data/osm_checks.json)", "", "| Check | Mode | Expect | Found | Allowed | Status |",
                  "|---|---|---|---:|---:|---|"]
        lines += [f"| {r['name_contains']} | {r['mode']} | {r['expect']} | {r['edges_found']} | {r['edges_allowed']} | **{r['status']}** |" for r in res]
        lines.append("")
    lines += ["## Known limitations", "",
              "- Time-conditional rules (`*:conditional`, e.g. weekend walking streets around Hoan Kiem Lake) are ignored.",
              "- Turn restrictions with a via-way are ignored; via-node restrictions are applied to motorcycle, e-bike and bicycle.",
              "- Lane-level rules (motorcycle lanes on large roads) and bans by time of day are not modelled.",
              "- Speeds are a static class-based model, not live traffic.", ""]
    return "\n".join(lines), summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--graph", default="data/graph.npz")
    ap.add_argument("--checks", default=str(DEFAULT_CHECKS))
    ap.add_argument("--out", default="reports/graph_validation.md")
    args = ap.parse_args(argv)
    g = RoadGraph.load(args.graph)
    checks = json.loads(Path(args.checks).read_text(encoding="utf-8"))["checks"] if Path(args.checks).exists() else None
    text, summary = report(g, checks)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(text)
    fails = [c for c in summary.get("checks", []) if c["status"] == "FAIL"]
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
