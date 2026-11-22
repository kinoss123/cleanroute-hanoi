"""Response-time test against a running backend.

    python scripts/loadtest.py --url http://localhost:8000 --requests 300 --concurrency 8 --out reports/loadtest.json

Mix: 70 % POST /routes (random OD pairs in the study area, random mode),
20 % GET /pollution/map (random step), 10 % POST /pollution/query (50 points).
Reports latency percentiles per endpoint, error rate and throughput.
Results depend on the machine and on the graph: always state both.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

BBOX = (20.985, 105.78, 21.075, 105.87)
MODES = ("motorcycle", "motorcycle", "motorcycle", "ebike", "bicycle", "walk")


def rnd_point(r: random.Random) -> dict:
    return {"lat": r.uniform(BBOX[0], BBOX[2]), "lon": r.uniform(BBOX[1], BBOX[3])}


def pct(v, q):
    s = sorted(v)
    return s[min(len(s) - 1, int(round(q / 100 * (len(s) - 1))))] if s else None


async def main_async(a) -> dict:
    r = random.Random(a.seed)
    lat: dict[str, list[float]] = {}
    codes: dict[str, dict[int, int]] = {}
    sem = asyncio.Semaphore(a.concurrency)
    async with httpx.AsyncClient(base_url=a.url, timeout=60) as c:
        status = (await c.get("/pollution/status")).json()
        n_steps = max(1, len(status.get("steps") or [1]))

        async def one(i: int):
            x = r.random()
            if x < 0.7:
                o, d = rnd_point(r), rnd_point(r)
                if r.random() < 0.5:  # keep many trips short like real use
                    d = {"lat": o["lat"] + r.uniform(-0.02, 0.02), "lon": o["lon"] + r.uniform(-0.02, 0.02)}
                name, req = "POST /routes", c.post("/routes", json={"origin": o, "destination": d, "mode": r.choice(MODES)})
            elif x < 0.9:
                name, req = "GET /pollution/map", c.get("/pollution/map", params={"step": r.randrange(n_steps)})
            else:
                t = datetime.now(timezone.utc).isoformat()
                pts = [{**rnd_point(r), "time": t} for _ in range(50)]
                name, req = "POST /pollution/query", c.post("/pollution/query", json={"points": pts})
            async with sem:
                t0 = time.perf_counter()
                try:
                    resp = await req
                    code = resp.status_code
                except httpx.HTTPError:
                    code = 0
                ms = (time.perf_counter() - t0) * 1000
            lat.setdefault(name, []).append(ms)
            codes.setdefault(name, {}).setdefault(code, 0)
            codes[name][code] += 1

        t_start = time.perf_counter()
        await asyncio.gather(*(one(i) for i in range(a.requests)))
        wall = time.perf_counter() - t_start
    out = {"url": a.url, "requests": a.requests, "concurrency": a.concurrency, "wall_s": round(wall, 2),
           "throughput_rps": round(a.requests / wall, 1), "endpoints": {}}
    for name, v in lat.items():
        ok = sum(n for code, n in codes[name].items() if 200 <= code < 300 or code in (400, 404))
        out["endpoints"][name] = {"n": len(v), "p50_ms": round(pct(v, 50), 1), "p95_ms": round(pct(v, 95), 1),
                                  "p99_ms": round(pct(v, 99), 1), "mean_ms": round(statistics.mean(v), 1),
                                  "status_codes": codes[name], "unexpected_errors": len(v) - ok}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--requests", type=int, default=300)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default="reports/loadtest.json")
    a = ap.parse_args(argv)
    res = asyncio.run(main_async(a))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
