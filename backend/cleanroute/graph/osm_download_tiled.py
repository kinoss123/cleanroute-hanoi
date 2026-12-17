"""Download a large area from Overpass in tiles, then merge them into one OSM XML file.

Public Overpass servers refuse or time out on one big query when they are busy (502/504 or an HTML
"too busy / timeout" page). Small tiles with a modest declared timeout and size get through.

    python -m cleanroute.graph.osm_download_tiled --bbox 20.944,105.743,21.091,105.912 --tiles 3x3 \
        --out data/hanoi_pilot_2026-12-17.osm

- Each tile is saved under <out>.tiles/ and checked (complete XML, no Overpass runtime-error remark).
  Re-running skips tiles that are already good, so an interrupted run can be resumed.
- Ways are complete even across tile edges: Overpass returns every node of a way that touches the tile.
- Merge: elements are de-duplicated by id. Tiles are seconds to minutes apart, so the merged header carries the
  OLDEST tile timestamp (osm_base) and <out>.tiles/manifest.json lists every tile's timestamp and size.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

from .osm_download import OVERPASS_URLS

HEADERS = {"User-Agent": "CleanRoute/1.0 (USTH course project; osm_download_tiled.py)", "Accept": "*/*"}


def tile_query(s: float, w: float, n: float, e: float, timeout_s: int = 180, maxsize: int = 256 * 1024 * 1024) -> str:
    return f"""
[out:xml][timeout:{timeout_s}][maxsize:{maxsize}][bbox:{s},{w},{n},{e}];
(
  way["highway"];
  node["highway"="traffic_signals"];
  node["crossing"="traffic_signals"];
  relation["type"="restriction"];
);
(._;>;);
out body;
""".strip()


def tiles(bbox: tuple[float, float, float, float], rows: int, cols: int):
    s, w, n, e = bbox
    dy, dx = (n - s) / rows, (e - w) / cols
    for r in range(rows):
        for c in range(cols):
            yield (r, c), (round(s + r * dy, 6), round(w + c * dx, 6), round(s + (r + 1) * dy, 6), round(w + (c + 1) * dx, 6))


def _explain(body: bytes) -> str:
    """Short readable reason from an Overpass error page or remark."""
    txt = body.decode("utf-8", errors="replace")
    m = re.search(r"<remark>(.*?)</remark>", txt, re.S)
    if m:
        return m.group(1).strip()[:300]
    ps = [re.sub(r"<[^>]+>", "", p).strip() for p in re.findall(r"<p>(.*?)</p>", txt, re.S)]
    ps = [p for p in ps if p]
    return (" | ".join(ps) or re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", txt)).strip())[:300]


def check_tile(path: Path) -> str | None:
    """None if the file is a complete Overpass OSM XML answer, else the reason it is not."""
    if not path.exists() or path.stat().st_size < 200:
        return "missing or empty"
    with open(path, "rb") as f:
        head = f.read(4000)
        f.seek(max(0, path.stat().st_size - 4000))
        tail = f.read()
    if b"<osm" not in head:
        return "not OSM XML: " + _explain(head)
    if b"</osm>" not in tail:
        return "truncated (no closing </osm>)"
    if b"runtime error" in head or b"runtime error" in tail:
        return "Overpass runtime error: " + _explain(head + tail)
    return None


def osm_base(path: Path) -> str | None:
    with open(path, "rb") as f:
        m = re.search(rb'osm_base="([^"]+)"', f.read(4000))
    return m.group(1).decode() if m else None


def fetch_tile(path: Path, bb, rounds: int = 4, pause_s: float = 20.0) -> None:
    q = tile_query(*bb)
    last = None
    for rnd in range(rounds):
        for url in OVERPASS_URLS:
            tmp = path.with_suffix(".part")
            try:
                print(f"    POST {url} (round {rnd + 1}) ...", flush=True)
                with httpx.stream("POST", url, data={"data": q}, headers=HEADERS, timeout=httpx.Timeout(400, connect=30)) as r:
                    if r.status_code != 200:
                        body = r.read()
                        raise RuntimeError(f"HTTP {r.status_code}: {_explain(body)}")
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
                bad = check_tile(tmp)
                if bad:
                    raise RuntimeError(bad)
                tmp.replace(path)
                print(f"    ok: {path.stat().st_size / 1e6:.1f} MB, osm_base {osm_base(path)}", flush=True)
                return
            except Exception as exc:  # noqa: BLE001 - try the next server
                last = exc
                print(f"      failed: {type(exc).__name__}: {str(exc)[:300]}", file=sys.stderr, flush=True)
        wait = pause_s * (rnd + 1)
        print(f"    all servers failed this round; waiting {wait:.0f} s", flush=True)
        time.sleep(wait)
    raise RuntimeError(f"tile {path.name} failed on every server: {last}")


def merge(tile_paths: list[Path], out: Path, bbox) -> dict:
    """De-duplicate nodes, ways and relations by id; write nodes, then ways, then relations, each sorted by id."""
    store = {"node": {}, "way": {}, "relation": {}}
    bases = []
    for p in tile_paths:
        bases.append(osm_base(p))
        for _, el in ET.iterparse(p, events=("end",)):
            if el.tag in store:
                el.tail = None
                store[el.tag].setdefault(int(el.get("id")), ET.tostring(el, encoding="unicode"))
                el.clear()
    known = [b for b in bases if b]
    base = min(known) if known else None
    s, w, n, e = bbox
    tmp = out.with_suffix(out.suffix + ".part")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<osm version="0.6" generator="CleanRoute osm_download_tiled (Overpass tiles)">\n')
        f.write("<note>The data included in this document is from www.openstreetmap.org. The data is made available under ODbL.</note>\n")
        if base:
            f.write(f'<meta osm_base="{base}"/>\n')
        f.write(f'  <bounds minlat="{s}" minlon="{w}" maxlat="{n}" maxlon="{e}"/>\n')
        for kind in ("node", "way", "relation"):
            for k in sorted(store[kind]):
                f.write("  " + store[kind][k] + "\n")
        f.write("</osm>\n")
    tmp.replace(out)
    return {"osm_base_oldest": base, "osm_base_per_tile": bases,
            "counts": {k: len(v) for k, v in store.items()}, "bytes": out.stat().st_size}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bbox", required=True, help="south,west,north,east")
    ap.add_argument("--tiles", default="3x3", help="ROWSxCOLS, e.g. 3x3 or 4x4")
    ap.add_argument("--out", required=True)
    ap.add_argument("--pause", type=float, default=5.0, help="seconds between tiles (be polite to the servers)")
    a = ap.parse_args(argv)
    bbox = tuple(map(float, a.bbox.split(",")))
    rows, cols = map(int, a.tiles.lower().split("x"))
    out = Path(a.out)
    tdir = out.parent / (out.name + ".tiles")
    tdir.mkdir(parents=True, exist_ok=True)
    paths, manifest = [], {"bbox": list(bbox), "tiles": []}
    all_t = list(tiles(bbox, rows, cols))
    for i, ((r, c), bb) in enumerate(all_t):
        p = tdir / f"tile_r{r}_c{c}.osm"
        print(f"[{i + 1}/{len(all_t)}] tile r{r} c{c} bbox {bb}", flush=True)
        if check_tile(p) is None:
            print("    already downloaded, skipping", flush=True)
        else:
            fetch_tile(p, bb)
            time.sleep(a.pause)
        paths.append(p)
        manifest["tiles"].append({"file": p.name, "bbox": list(bb), "osm_base": osm_base(p), "bytes": p.stat().st_size,
                                  "downloaded_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(p.stat().st_mtime))})
    print("merging ...", flush=True)
    info = merge(paths, out, bbox)
    manifest["merged"] = {"file": out.name, **info}
    (tdir / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"saved {out} ({info['bytes'] / 1e6:.1f} MB): {info['counts']}; oldest osm_base {info['osm_base_oldest']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
