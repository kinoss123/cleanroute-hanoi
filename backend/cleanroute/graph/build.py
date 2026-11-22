"""Build the CleanRoute road graph from an OSM extract (.osm, .osm.pbf, .osm.bz2).

Usage
-----
    python -m cleanroute.graph.build --osm data/hanoi_inner.osm.pbf --out data/graph.npz

The same input file always produces the same graph (deterministic ordering),
so the graph can be regenerated from source at any time.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import osmium

from ..geo import INNER_HANOI, BBox, haversine_m
from .model import RoadGraph
from .modes import (ALL_MODES, HIGHWAY_INDEX, RULES_VERSION, SIGNAL_DELAY_S, Mode, base_class,
                    directional_access, restriction_modes, speed_kmh)

log = logging.getLogger("cleanroute.graph.build")

KEEP_TAGS = {
    "highway", "name", "oneway", "junction", "access", "vehicle", "motor_vehicle", "motorcycle",
    "bicycle", "electric_bicycle", "foot", "maxspeed", "motorroad", "cycleway", "cycleway:left",
    "oneway:bicycle", "oneway:motorcycle", "oneway:motor_vehicle", "oneway:electric_bicycle", "oneway:foot",
    "area", "bridge", "tunnel", "layer",
}


class _Collector(osmium.SimpleHandler):
    def __init__(self, bbox: BBox):
        super().__init__()
        self.bbox = bbox
        self.signals: set[int] = set()
        self.ways: list[tuple[int, list[int], list[tuple[float, float]], dict[str, str], dict]] = []
        self.restrictions: list[tuple[int, int, int, str, int]] = []
        self.unsupported_restrictions = 0
        self.skipped_ways = 0
        self.excluded_names: dict[str, int] = {}

    def node(self, n):
        t = n.tags
        if t.get("highway") == "traffic_signals" or t.get("crossing") == "traffic_signals":
            self.signals.add(n.id)

    def way(self, w):
        hw = w.tags.get("highway")
        if hw is None or base_class(hw) is None:
            return
        tags = {k: v for k, v in w.tags if k in KEEP_TAGS}
        access = directional_access(tags)
        if access is None or not any(f or b for f, b in access.values()):
            self.skipped_ways += 1
            name = tags.get("name")
            if name and len(self.excluded_names) < 5000:
                self.excluded_names[name] = self.excluded_names.get(name, 0) + 1
            return
        refs, coords = [], []
        inside = False
        for nd in w.nodes:
            if not nd.location.valid():
                continue
            lat, lon = nd.location.lat, nd.location.lon
            refs.append(nd.ref)
            coords.append((lat, lon))
            if not inside and self.bbox.contains(lat, lon, margin_deg=0.002):
                inside = True
        if len(refs) < 2 or not inside:
            return
        self.ways.append((w.id, refs, coords, tags, access))

    def relation(self, r):
        if r.tags.get("type") != "restriction":
            return
        kind, mask = restriction_modes(dict(r.tags))
        if kind is None or mask == 0:
            return
        frm = via = to = None
        for m in r.members:
            if m.role == "from" and m.type == "w":
                frm = m.ref
            elif m.role == "to" and m.type == "w":
                to = m.ref
            elif m.role == "via":
                if m.type == "n":
                    via = m.ref
                else:
                    via = None
                    self.unsupported_restrictions += 1
                    return
        if frm is not None and via is not None and to is not None:
            self.restrictions.append((frm, via, to, kind, mask))


def _points_along(geom, length, fractions):
    out = []
    seglens = [haversine_m(a[0], a[1], b[0], b[1]) for a, b in zip(geom, geom[1:])]
    for frac in fractions:
        target, acc = length * frac, 0.0
        point = geom[-1]
        for (a, b), d in zip(zip(geom, geom[1:]), seglens):
            if d > 0 and acc + d >= target:
                f = (target - acc) / d
                point = (a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]))
                break
            acc += d
        out.append(point)
    return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_graph(osm_path: str | Path, bbox: BBox = INNER_HANOI, source_note: str | None = None) -> RoadGraph:
    osm_path = Path(osm_path)
    t0 = time.perf_counter()
    c = _Collector(bbox)
    c.apply_file(str(osm_path), locations=True)
    c.ways.sort(key=lambda w: w[0])
    log.info("parsed %d routable ways, %d restrictions in %.1fs", len(c.ways), len(c.restrictions), time.perf_counter() - t0)

    usage: dict[int, int] = {}
    for _, refs, _, _, _ in c.ways:
        for r in refs:
            usage[r] = usage.get(r, 0) + 1
        usage[refs[0]] = usage.get(refs[0], 0) + 1
        usage[refs[-1]] = usage.get(refs[-1], 0) + 1
        if refs[0] == refs[-1] and len(refs) > 3:  # closed way: split it so no self-loop edge remains
            mid = refs[len(refs) // 2]
            usage[mid] = usage.get(mid, 0) + 2

    node_index: dict[int, int] = {}
    node_lat: list[float] = []
    node_lon: list[float] = []
    node_osm: list[int] = []

    def nid(ref: int, lat: float, lon: float) -> int:
        i = node_index.get(ref)
        if i is None:
            i = len(node_lat)
            node_index[ref] = i
            node_lat.append(lat)
            node_lon.append(lon)
            node_osm.append(ref)
        return i

    names: list[str] = []
    name_index: dict[str, int] = {}
    E_u, E_v, E_len, E_way, E_cls, E_name, E_modes, E_twin = [], [], [], [], [], [], [], []
    E_time: list[list[float]] = [[] for _ in ALL_MODES]
    G_off = [0]
    G_lat: list[float] = []
    G_lon: list[float] = []
    M_lat: list[float] = []
    M_lon: list[float] = []

    def add_edge(u, v, length, way_id, cls_i, name_i, mask, times, geom):
        e = len(E_u)
        E_u.append(u); E_v.append(v); E_len.append(length); E_way.append(way_id)
        E_cls.append(cls_i); E_name.append(name_i); E_modes.append(mask); E_twin.append(-1)
        for m in ALL_MODES:
            E_time[int(m)].append(times[int(m)])
        for la, lo in geom:
            G_lat.append(la); G_lon.append(lo)
        G_off.append(len(G_lat))
        # sample points at 25/50/75 % of the length (used for PM2.5 lookup)
        pts = _points_along(geom, length, (0.25, 0.5, 0.75))
        M_lat.append([p[0] for p in pts]); M_lon.append([p[1] for p in pts])
        return e

    for way_id, refs, coords, tags, access in c.ways:
        cls_i = HIGHWAY_INDEX[base_class(tags["highway"])]
        name = tags.get("name")
        if name:
            name_i = name_index.get(name)
            if name_i is None:
                name_i = len(names)
                name_index[name] = name_i
                names.append(name)
        else:
            name_i = -1
        speeds = [speed_kmh(tags, m) for m in ALL_MODES]
        fwd_mask = sum(m.bit for m in ALL_MODES if access[m][0])
        bwd_mask = sum(m.bit for m in ALL_MODES if access[m][1])
        start = 0
        for i in range(1, len(refs)):
            if i != len(refs) - 1 and usage.get(refs[i], 0) < 2:
                continue
            seg_refs = refs[start:i + 1]
            seg = coords[start:i + 1]
            start = i
            length = sum(haversine_m(a[0], a[1], b[0], b[1]) for a, b in zip(seg, seg[1:]))
            if length < 0.05:
                continue
            u = nid(seg_refs[0], *seg[0])
            v = nid(seg_refs[-1], *seg[-1])
            if u == v and len(seg) < 3:
                continue
            sig_fwd = sum(1 for r in seg_refs[1:] if r in c.signals)
            sig_bwd = sum(1 for r in seg_refs[:-1] if r in c.signals)
            ef = eb = -1
            if fwd_mask:
                times = [length / (speeds[int(m)] / 3.6) + sig_fwd * SIGNAL_DELAY_S[m] if access[m][0] else np.inf for m in ALL_MODES]
                ef = add_edge(u, v, length, way_id, cls_i, name_i, fwd_mask, times, seg)
            if bwd_mask:
                times = [length / (speeds[int(m)] / 3.6) + sig_bwd * SIGNAL_DELAY_S[m] if access[m][1] else np.inf for m in ALL_MODES]
                eb = add_edge(v, u, length, way_id, cls_i, name_i, bwd_mask, times, seg[::-1])
            if ef >= 0 and eb >= 0:
                E_twin[ef] = eb
                E_twin[eb] = ef

    signal_flags = np.array([r in c.signals for r in node_osm], dtype=bool)
    R = [(f, node_index[v], t, 0 if k == "no" else 1, m) for f, v, t, k, m in c.restrictions
         if v in node_index and not (f == t and k == "no")]

    g = RoadGraph(
        meta={},
        node_lat=np.asarray(node_lat, dtype=np.float64),
        node_lon=np.asarray(node_lon, dtype=np.float64),
        node_osm=np.asarray(node_osm, dtype=np.int64),
        node_signal=signal_flags,
        edge_u=np.asarray(E_u, dtype=np.int32),
        edge_v=np.asarray(E_v, dtype=np.int32),
        edge_len=np.asarray(E_len, dtype=np.float32),
        edge_way=np.asarray(E_way, dtype=np.int64),
        edge_cls=np.asarray(E_cls, dtype=np.uint8),
        edge_name=np.asarray(E_name, dtype=np.int32),
        edge_modes=np.asarray(E_modes, dtype=np.uint8),
        edge_time=np.asarray(E_time, dtype=np.float32),
        edge_twin=np.asarray(E_twin, dtype=np.int32),
        geom_off=np.asarray(G_off, dtype=np.int64),
        geom_lat=np.asarray(G_lat, dtype=np.float64),
        geom_lon=np.asarray(G_lon, dtype=np.float64),
        edge_samp_lat=np.asarray(M_lat, dtype=np.float64).reshape(-1, 3),
        edge_samp_lon=np.asarray(M_lon, dtype=np.float64).reshape(-1, 3),
        r_from_way=np.asarray([r[0] for r in R], dtype=np.int64),
        r_via_node=np.asarray([r[1] for r in R], dtype=np.int32),
        r_to_way=np.asarray([r[2] for r in R], dtype=np.int64),
        r_kind=np.asarray([r[3] for r in R], dtype=np.int8),
        r_modes=np.asarray([r[4] for r in R], dtype=np.uint8),
        names=names,
    )
    stats = g.compute_components()
    g.meta.update({
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_file": osm_path.name,
        "source_sha256": _sha256(osm_path),
        "source_note": source_note,
        "bbox": bbox.as_list(),
        "rules_version": RULES_VERSION,
        "n_nodes": g.n_nodes,
        "n_edges": g.n_edges,
        "n_ways": len(c.ways),
        "n_restrictions": len(R),
        "n_restrictions_unsupported_via_way": c.unsupported_restrictions,
        "n_signals": int(signal_flags.sum()),
        "n_ways_excluded_no_access": c.skipped_ways,
        "excluded_named_ways": dict(sorted(c.excluded_names.items())),
        "components": stats,
        "speed_model": "static class-based mean speeds (no live traffic); see cleanroute/graph/modes.py",
        "build_seconds": round(time.perf_counter() - t0, 2),
    })
    return g


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--osm", required=True, help="OSM extract (.osm/.osm.pbf/.osm.bz2)")
    ap.add_argument("--out", default="data/graph.npz")
    ap.add_argument("--bbox", help="south,west,north,east (default: inner Hanoi study area)")
    ap.add_argument("--note", help="free-text provenance note stored in metadata")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    bbox = BBox(*map(float, args.bbox.split(","))) if args.bbox else INNER_HANOI
    g = build_graph(args.osm, bbox, args.note)
    g.save(args.out)
    print(json.dumps({k: g.meta[k] for k in ("n_nodes", "n_edges", "n_restrictions", "components", "build_seconds")}, indent=2))
    print(f"saved {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
