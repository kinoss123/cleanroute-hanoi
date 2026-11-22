"""Synthetic OSM files for tests and offline demos.

THESE ARE NOT REAL ROADS. They exist so that the full pipeline (OSM parsing,
graph building, routing, API, UI) can be exercised without network access to
OpenStreetMap. Every way carries ``note=SYNTHETIC`` and the graph metadata
records ``source_note`` so a synthetic graph can never be mistaken for the
Hanoi network.
"""
from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path
from xml.sax.saxutils import quoteattr

from ..geo import INNER_HANOI


class OsmWriter:
    def __init__(self):
        self.nodes: list[tuple[int, float, float, dict]] = []
        self.ways: list[tuple[int, list[int], dict]] = []
        self.rels: list[tuple[int, list[tuple[str, int, str]], dict]] = []

    def node(self, nid: int, lat: float, lon: float, **tags) -> int:
        self.nodes.append((nid, lat, lon, tags))
        return nid

    def way(self, wid: int, refs: list[int], **tags) -> int:
        tags.setdefault("note", "SYNTHETIC")
        self.ways.append((wid, refs, {k.replace("__", ":"): v for k, v in tags.items()}))
        return wid

    def restriction(self, rid: int, frm: int, via: int, to: int, value: str, **tags):
        tags = {"type": "restriction", "restriction": value, **tags}
        self.rels.append((rid, [("w", frm, "from"), ("n", via, "via"), ("w", to, "to")], tags))

    def write(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n<osm version="0.6" generator="cleanroute-synthetic">\n')
            for nid, lat, lon, tags in self.nodes:
                if tags:
                    f.write(f'  <node id="{nid}" version="1" lat="{lat:.7f}" lon="{lon:.7f}">\n')
                    for k, v in tags.items():
                        f.write(f"    <tag k={quoteattr(k)} v={quoteattr(str(v))}/>\n")
                    f.write("  </node>\n")
                else:
                    f.write(f'  <node id="{nid}" version="1" lat="{lat:.7f}" lon="{lon:.7f}"/>\n')
            for wid, refs, tags in self.ways:
                f.write(f'  <way id="{wid}" version="1">\n')
                for r in refs:
                    f.write(f'    <nd ref="{r}"/>\n')
                for k, v in tags.items():
                    f.write(f"    <tag k={quoteattr(k)} v={quoteattr(str(v))}/>\n")
                f.write("  </way>\n")
            for rid, members, tags in self.rels:
                f.write(f'  <relation id="{rid}" version="1">\n')
                for t, ref, role in members:
                    typ = {"w": "way", "n": "node"}[t]
                    f.write(f'    <member type="{typ}" ref="{ref}" role="{role}"/>\n')
                for k, v in tags.items():
                    f.write(f"    <tag k={quoteattr(k)} v={quoteattr(str(v))}/>\n")
                f.write("  </relation>\n")
            f.write("</osm>\n")
        return path


# ---------------------------------------------------------------------------
# Small hand-checked scenario network used by the unit tests
# ---------------------------------------------------------------------------
LAT0, LON0 = 21.0200, 105.8300
DLAT, DLON = 0.0009, 0.00097  # ~100 m x ~100 m


def grid_pos(r: float, c: float) -> tuple[float, float]:
    return LAT0 + r * DLAT, LON0 + c * DLON


def scenario_network(path: str | Path) -> Path:
    """3x3 block + roundabout + island. See tests/test_graph_build.py for the expected behaviour.

        n7 --- n8 --- n9 -- roundabout (r1,r2,r3)
        |      |      |
        n4 --- n5 --- n6        n5 has traffic signals
        |      :      |         n2-n5 is a footway, n5-n8 is motorcycle=no
        n1 ->- n2 ->- n3        w101 is one-way east, bicycles may contraflow
    """
    w = OsmWriter()
    ids = {}
    k = 1
    for r in range(3):
        for c in range(3):
            lat, lon = grid_pos(r, c)
            tags = {"highway": "traffic_signals"} if (r, c) == (1, 1) else {}
            ids[(r, c)] = w.node(k, lat, lon, **tags)
            k += 1
    n = lambda r, c: ids[(r, c)]  # noqa: E731
    # interior shape point on w103 to test geometry splitting
    w.node(50, *grid_pos(0.5, -0.05))
    w.way(101, [n(0, 0), n(0, 1), n(0, 2)], highway="residential", name="Oneway St", oneway="yes", oneway__bicycle="no")
    w.way(102, [n(1, 0), n(1, 1), n(1, 2)], highway="tertiary", name="Middle Rd")
    w.way(103, [n(0, 0), 50, n(1, 0), n(2, 0)], highway="residential", name="West St")
    w.way(104, [n(0, 2), n(1, 2), n(2, 2)], highway="residential", name="East St")
    w.way(105, [n(2, 0), n(2, 1), n(2, 2)], highway="residential", name="North St")
    w.way(106, [n(0, 1), n(1, 1)], highway="footway", name="Footpath")
    w.way(107, [n(1, 1), n(2, 1)], highway="trunk", name="Elevated", motorcycle="no")
    # motorway shortcut (nobody allowed) and a private service road
    w.node(60, *grid_pos(1.0, 1.9))
    w.way(110, [n(2, 0), 60, n(2, 2)], highway="motorway", name="Expressway")
    w.way(111, [n(1, 0), n(2, 1)], highway="service", access="private")
    # roundabout east of n9, counter-clockwise as listed
    r1 = w.node(71, *grid_pos(2.0, 3.0))
    r2 = w.node(72, *grid_pos(2.4, 3.4))
    r3 = w.node(73, *grid_pos(1.6, 3.4))
    w.way(112, [r1, r3, r2, r1], highway="tertiary", junction="roundabout")
    w.way(113, [n(2, 2), r1], highway="tertiary", name="Link")
    w.way(114, [r2, w.node(74, *grid_pos(2.8, 3.8))], highway="residential", name="Exit North")
    w.way(115, [r3, w.node(75, *grid_pos(1.2, 3.8))], highway="residential", name="Exit South")
    # isolated island (no connection to the rest)
    i1 = w.node(81, *grid_pos(0.0, 6.0))
    i2 = w.node(82, *grid_pos(0.0, 6.5))
    w.way(120, [i1, i2], highway="residential", name="Island")
    # no left turn from West St into Middle Rd at n4 (bicycles exempt)
    w.restriction(901, 103, n(1, 0), 102, "no_left_turn", **{"except": "bicycle"})
    return w.write(path)


# ---------------------------------------------------------------------------
# Synthetic demo city covering the study box (offline demo / benchmarks only)
# ---------------------------------------------------------------------------
def synthetic_city(path: str | Path, rows: int = 110, cols: int = 100, seed: int = 7) -> Path:
    rnd = random.Random(seed)
    b = INNER_HANOI
    w = OsmWriter()
    dlat = (b.north - b.south) / (rows - 1)
    dlon = (b.east - b.west) / (cols - 1)
    nid = lambda r, c: 1 + r * cols + c  # noqa: E731
    for r in range(rows):
        for c in range(cols):
            jitter_lat = rnd.uniform(-0.15, 0.15) * dlat
            jitter_lon = rnd.uniform(-0.15, 0.15) * dlon
            tags = {"highway": "traffic_signals"} if (r % 10 == 0 and c % 10 == 0) else {}
            w.node(nid(r, c), b.south + r * dlat + jitter_lat, b.west + c * dlon + jitter_lon, **tags)

    def cls_for(i: int) -> str:
        if i % 10 == 0:
            return "primary"
        if i % 5 == 0:
            return "secondary"
        if i % 2 == 0:
            return "tertiary"
        return "residential"

    wid = 1_000_000
    row_blocks: dict[tuple[int, int], int] = {}
    col_blocks: dict[tuple[int, int], int] = {}
    for r in range(rows):  # east-west streets, split into blocks of 10
        cls = cls_for(r)
        for c0 in range(0, cols - 1, 10):
            refs = [nid(r, c) for c in range(c0, min(c0 + 11, cols))]
            tags = {"highway": cls, "name": f"Synthetic Row {r}"}
            if cls == "residential" and r % 3 == 1:
                tags["oneway"] = "yes" if (r // 3) % 2 == 0 else "-1"
                if r % 6 == 1:
                    tags["oneway:bicycle"] = "no"
            if cls == "residential" and rnd.random() < 0.03:
                tags["access"] = "private"
            w.way(wid, refs, **tags)
            row_blocks[(r, c0)] = wid
            wid += 1
    for c in range(cols):  # north-south streets
        cls = cls_for(c)
        for r0 in range(0, rows - 1, 10):
            refs = [nid(r, c) for r in range(r0, min(r0 + 11, rows))]
            tags = {"highway": cls, "name": f"Synthetic Col {c}"}
            if cls == "residential" and c % 3 == 1:
                tags["oneway"] = "yes" if (c // 3) % 2 == 0 else "-1"
            w.way(wid, refs, **tags)
            col_blocks[(c, r0)] = wid
            wid += 1
    # an elevated diagonal that motorcycles may not use (like an elevated ring road)
    diag = [nid(i, int(i * (cols - 1) / (rows - 1))) for i in range(5, rows - 5)]
    w.way(wid, diag, highway="trunk", name="Synthetic Elevated", motorcycle="no", bicycle="no", foot="no", bridge="yes", layer="1")
    wid += 1
    # pedestrian shortcuts inside blocks
    for _ in range(rows * cols // 60):
        r, c = rnd.randrange(1, rows - 1), rnd.randrange(1, cols - 1)
        w.way(wid, [nid(r, c), nid(r + 1, c + 1)], highway="footway")
        wid += 1
    # turn bans at some primary/primary intersections: northbound -> eastbound
    rid = 5_000_000
    for r in range(10, rows - 1, 20):
        for c in range(10, cols - 1, 20):
            frm, to = col_blocks.get((c, r - 10)), row_blocks.get((r, c))
            if frm and to:
                w.restriction(rid, frm, nid(r, c), to, "no_right_turn")
                rid += 1
    return w.write(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Write synthetic OSM test files (NOT real roads)")
    ap.add_argument("kind", choices=["scenario", "city"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--rows", type=int, default=110)
    ap.add_argument("--cols", type=int, default=100)
    args = ap.parse_args(argv)
    if args.kind == "scenario":
        scenario_network(args.out)
    else:
        synthetic_city(args.out, args.rows, args.cols)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
