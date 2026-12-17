"""Download the OSM data for the study area from the Overpass API.

    python -m cleanroute.graph.osm_download --out data/hanoi_inner.osm

Alternative (recommended for reproducible snapshots): take the Geofabrik
Vietnam extract and clip it with osmium-tool:

    wget https://download.geofabrik.de/asia/vietnam-latest.osm.pbf
    osmium extract -b 105.770,20.975,105.880,21.085 vietnam-latest.osm.pbf -o data/hanoi_inner.osm.pbf

Either way, record the download date: OSM changes daily and the graph
metadata stores the file hash so results can be traced back to a snapshot.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

from ..geo import INNER_HANOI, BBox

OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)


def overpass_query(b: BBox) -> str:
    bb = f"{b.south},{b.west},{b.north},{b.east}"
    return f"""
[out:xml][timeout:600][maxsize:1073741824][bbox:{bb}];
(
  way["highway"];
  node["highway"="traffic_signals"];
  node["crossing"="traffic_signals"];
  relation["type"="restriction"];
);
(._;>;);
out body;
""".strip()


def download(out: Path, bbox: BBox = INNER_HANOI, retries: int = 3) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    query = overpass_query(bbox)
    last_exc: Exception | None = None
    for attempt in range(retries):
        for url in OVERPASS_URLS:
            try:
                print(f"POST {url} (attempt {attempt + 1}) ...", flush=True)
                tmp = out.with_suffix(out.suffix + ".part")
                # overpass-api.de answers 406 to clients without a descriptive User-Agent
                headers = {"User-Agent": "CleanRoute/1.0 (USTH course project; osm_download.py)", "Accept": "*/*"}
                with httpx.stream("POST", url, data={"data": query}, headers=headers,
                                  timeout=httpx.Timeout(900, connect=30)) as r:
                    r.raise_for_status()
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
                head = tmp.read_bytes()[:2000]
                if b"<osm" not in head:
                    raise RuntimeError("response is not OSM XML: " + head[:200].decode(errors="replace"))
                tmp.replace(out)
                print(f"saved {out} ({out.stat().st_size / 1e6:.1f} MB)")
                return out
            except Exception as exc:  # noqa: BLE001 - try the next mirror
                last_exc = exc
                print(f"  failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        time.sleep(10 * (attempt + 1))
    raise RuntimeError(f"Overpass download failed: {last_exc}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="data/hanoi_inner.osm")
    ap.add_argument("--bbox", help="south,west,north,east")
    args = ap.parse_args(argv)
    bbox = BBox(*map(float, args.bbox.split(","))) if args.bbox else INNER_HANOI
    download(Path(args.out), bbox)
    return 0


if __name__ == "__main__":
    sys.exit(main())
