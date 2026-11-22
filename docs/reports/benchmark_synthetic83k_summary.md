# Routing benchmark

> Reductions in ESTIMATED exposure on a PREDICTED field; not measured or inhaled exposure. Forecast is MOCK data: numbers do not describe Hanoi.

- Graph: `city.osm` (83,192 nodes, 334,188 edges), note: SYNTHETIC demo city
- Forecast: `mock-20261118T1245Z` (source mock), departure 2026-11-18T12:45:00Z
- OD pairs: 1000 (straight-line 1.0-8.0 km, seed 2026); walking capped at 3.0 km
- Machine: Python 3.13.18 on Linux-6.18.44-fc-v595-x86_64-with-glibc2.39

| Mode | Strategy | n | Median dist (km) | Median time (min) | Exposure reduction mean / median / p90 (%) | Time penalty mean / median / p90 (%) | Same as fastest | Invalid |
|---|---|---:|---:|---:|---|---|---:|---:|
| motorcycle | fastest | 1000 | 6.11 | 14.79 | 0 / 0.0 / 0 | 0 / 0.0 / 0 | 100% | 0 |
| motorcycle | cleanest | 1000 | 6.16 | 14.87 | 2.31 / 0.96 / 6.85 | 0.62 / 0.36 / 1.54 | 25% | 0 |
| motorcycle | balanced | 1000 | 6.14 | 14.85 | 2.21 / 0.86 / 6.67 | 0.36 / 0.15 / 1.09 | 33% | 0 |
| ebike | fastest | 1000 | 5.99 | 18.22 | 0 / 0.0 / 0 | 0 / 0.0 / 0 | 100% | 0 |
| ebike | cleanest | 1000 | 6.06 | 18.39 | 2.01 / 0.67 / 5.93 | 0.83 / 0.4 / 2.37 | 27% | 0 |
| ebike | balanced | 1000 | 6.03 | 18.31 | 1.86 / 0.5 / 5.74 | 0.42 / 0.09 / 1.3 | 36% | 0 |
| bicycle | fastest | 1000 | 6.01 | 26.31 | 0 / 0.0 / 0 | 0 / 0.0 / 0 | 100% | 0 |
| bicycle | cleanest | 1000 | 6.08 | 26.52 | 2.31 / 0.98 / 6.69 | 0.67 / 0.39 / 1.59 | 23% | 0 |
| bicycle | balanced | 1000 | 6.06 | 26.47 | 2.2 / 0.82 / 6.51 | 0.37 / 0.17 / 1.07 | 31% | 0 |
| walk | fastest | 201 | 2.6 | 32.49 | 0 / 0 / 0 | 0 / 0 / 0 | 100% | 0 |
| walk | cleanest | 201 | 2.61 | 32.64 | 0.4 / 0 / 1.32 | 0.32 / 0 / 1.13 | 50% | 0 |
| walk | balanced | 201 | 2.6 | 32.49 | 0.31 / 0 / 0.97 | 0.1 / 0 / 0.29 | 68% | 0 |

| Mode | Plans | Errors | Compute ms median | p95 | max |
|---|---:|---:|---:|---:|---:|
| motorcycle | 1000 | 0 | 56.1 | 166.4 | 336.7 |
| ebike | 1000 | 0 | 54.5 | 166.3 | 259.1 |
| bicycle | 1000 | 0 | 53.9 | 166.3 | 248.5 |
| walk | 201 | 0 | 9.9 | 29.5 | 239.8 |

Compute time = full plan (snap + fastest + cleanest + 3 balanced candidates + evaluation), single request.