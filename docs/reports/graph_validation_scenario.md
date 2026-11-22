# Road graph validation report

> **SYNTHETIC GRAPH** - not real roads. Results below only test the pipeline.

- Source file: `scenario.osm` (sha256 `2229726232d5f5d4...`)
- Built: 2026-11-18T12:50:57+00:00, rules version 2026.11-r1
- Bounding box: [20.975, 105.77, 21.085, 105.88]
- Nodes: 16  Directed edges: 38  Ways: 12
- Traffic signal nodes: 1
- Turn restrictions applied: 1 (via-way restrictions not supported: 0)

## Per-mode network

| Mode | Edges | Length (km) | SCC count | Largest SCC (nodes) | Nodes outside largest SCC |
|---|---:|---:|---:|---:|---:|
| motorcycle | 29 | 2.5 | 2 | 14 | 2 |
| ebike | 33 | 2.9 | 2 | 14 | 2 |
| bicycle | 33 | 2.9 | 2 | 14 | 2 |
| walk | 38 | 3.3 | 2 | 14 | 2 |

## One-way handling

- Directed edges one-way for motorcycles: 5
- Edges where bicycles may ride against motorcycle one-way: 2

## Road classes (directed edges)

| highway | edges |
|---|---:|
| residential | 22 |
| tertiary | 12 |
| footway | 2 |
| trunk | 2 |

## Review list: vehicle roads closed to motorcycles

Check each against reality; these usually come from `motorcycle=no` tags.

| Road | Length (m, both directions) |
|---|---:|
| Oneway St | 201 |
| Elevated | 200 |
| (unnamed tertiary) | 194 |

## Named ways excluded entirely (closed to all four modes)

2 ways had no permitted mode. Named examples: Expressway

## Longest edges (possible missing intersections)

| Edge | Road | highway | Length (m) |
|---:|---|---|---:|
| 0 | Oneway St | residential | 101 |
| 1 | Oneway St | residential | 101 |
| 2 | Oneway St | residential | 101 |
| 3 | Oneway St | residential | 101 |
| 4 | Middle Rd | tertiary | 101 |
| 5 | Middle Rd | tertiary | 101 |
| 6 | Middle Rd | tertiary | 101 |
| 7 | Middle Rd | tertiary | 101 |
| 19 | North St | residential | 101 |
| 18 | North St | residential | 101 |

## Explicit checks (data/osm_checks.json)

| Check | Mode | Expect | Found | Allowed | Status |
|---|---|---|---:|---:|---|
| Vành đai 3 trên cao | motorcycle | forbidden | 0 | 0 | **NOT_FOUND** |
| Vành đai 2 trên cao | motorcycle | forbidden | 0 | 0 | **NOT_FOUND** |
| Vành đai 3 trên cao | bicycle | forbidden | 0 | 0 | **NOT_FOUND** |
| Đinh Tiên Hoàng | motorcycle | allowed | 0 | 0 | **NOT_FOUND** |
| Synthetic Elevated | motorcycle | forbidden | 0 | 0 | **NOT_FOUND** |

## Known limitations

- Time-conditional rules (`*:conditional`, e.g. weekend walking streets around Hoan Kiem Lake) are ignored.
- Turn restrictions with a via-way are ignored; via-node restrictions are applied to motorcycle, e-bike and bicycle.
- Lane-level rules (motorcycle lanes on large roads) and bans by time of day are not modelled.
- Speeds are a static class-based model, not live traffic.
