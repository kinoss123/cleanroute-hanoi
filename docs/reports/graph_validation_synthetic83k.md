# Road graph validation report

> **SYNTHETIC GRAPH** - not real roads. Results below only test the pipeline.

- Source file: `city.osm` (sha256 `531db42727427de5...`)
- Built: 2026-11-18T12:31:26+00:00, rules version 2026.11-r1
- Bounding box: [20.975, 105.77, 21.085, 105.88]
- Nodes: 83,192  Directed edges: 334,188  Ways: 18,108
- Traffic signal nodes: 840
- Turn restrictions applied: 210 (via-way restrictions not supported: 0)

## Per-mode network

| Mode | Edges | Length (km) | SCC count | Largest SCC (nodes) | Nodes outside largest SCC |
|---|---:|---:|---:|---:|---:|
| motorcycle | 309,318 | 12,812.8 | 1 | 83,192 | 0 |
| ebike | 320,139 | 13,258.9 | 1 | 83,192 | 0 |
| bicycle | 320,139 | 13,258.9 | 1 | 83,192 | 0 |
| walk | 334,188 | 13,890.5 | 1 | 83,192 | 0 |

## One-way handling

- Directed edges one-way for motorcycles: 22,070
- Edges where bicycles may ride against motorcycle one-way: 10,821

## Road classes (directed edges)

| highway | edges |
|---|---:|
| tertiary | 133,218 |
| residential | 131,382 |
| primary | 33,480 |
| secondary | 33,308 |
| footway | 2,800 |

## Review list: vehicle roads closed to motorcycles

Check each against reality; these usually come from `motorcycle=no` tags.

| Road | Length (m, both directions) |
|---|---:|
| Synthetic Col 103 | 12,348 |
| Synthetic Col 7 | 12,341 |
| Synthetic Col 67 | 12,340 |
| Synthetic Col 259 | 12,339 |
| Synthetic Col 121 | 12,337 |
| Synthetic Col 211 | 12,335 |
| Synthetic Col 163 | 12,333 |
| Synthetic Col 133 | 12,330 |
| Synthetic Col 139 | 12,329 |
| Synthetic Col 187 | 12,328 |
| Synthetic Col 43 | 12,328 |
| Synthetic Col 199 | 12,327 |
| Synthetic Col 31 | 12,327 |
| Synthetic Col 79 | 12,327 |
| Synthetic Col 223 | 12,327 |
| Synthetic Col 181 | 12,326 |
| Synthetic Col 157 | 12,326 |
| Synthetic Col 61 | 12,325 |
| Synthetic Col 241 | 12,325 |
| Synthetic Col 193 | 12,325 |
| Synthetic Col 151 | 12,324 |
| Synthetic Col 91 | 12,324 |
| Synthetic Col 73 | 12,323 |
| Synthetic Col 19 | 12,323 |
| Synthetic Col 271 | 12,322 |
| Synthetic Col 217 | 12,322 |
| Synthetic Col 49 | 12,322 |
| Synthetic Col 229 | 12,320 |
| Synthetic Col 13 | 12,318 |
| Synthetic Col 109 | 12,318 |
| Synthetic Col 37 | 12,315 |
| Synthetic Col 169 | 12,315 |
| Synthetic Col 277 | 12,315 |
| Synthetic Col 1 | 12,312 |
| Synthetic Col 253 | 12,312 |
| Synthetic Col 127 | 12,310 |
| Synthetic Col 97 | 12,304 |
| Synthetic Col 247 | 12,303 |
| Synthetic Row 61 | 11,517 |
| Synthetic Row 37 | 11,516 |

## Named ways excluded entirely (closed to all four modes)

93 ways had no permitted mode. Named examples: Synthetic Elevated, Synthetic Row 1, Synthetic Row 101, Synthetic Row 107, Synthetic Row 109, Synthetic Row 117, Synthetic Row 129, Synthetic Row 13, Synthetic Row 131, Synthetic Row 133, Synthetic Row 139, Synthetic Row 143, Synthetic Row 149, Synthetic Row 151, Synthetic Row 157, Synthetic Row 159, Synthetic Row 161, Synthetic Row 163, Synthetic Row 167, Synthetic Row 171, Synthetic Row 179, Synthetic Row 181, Synthetic Row 183, Synthetic Row 187, Synthetic Row 19, Synthetic Row 191, Synthetic Row 197, Synthetic Row 199, Synthetic Row 203, Synthetic Row 207

## Longest edges (possible missing intersections)

| Edge | Road | highway | Length (m) |
|---:|---|---|---:|
| 231365 | Synthetic Col 111 | residential | 94 |
| 231364 | Synthetic Col 111 | residential | 94 |
| 256569 | Synthetic Col 153 | residential | 94 |
| 256568 | Synthetic Col 153 | residential | 94 |
| 329205 | Synthetic Col 276 | tertiary | 93 |
| 329204 | Synthetic Col 276 | tertiary | 93 |
| 174360 | Synthetic Col 14 | tertiary | 93 |
| 174361 | Synthetic Col 14 | tertiary | 93 |
| 267138 | Synthetic Col 171 | residential | 93 |
| 267139 | Synthetic Col 171 | residential | 93 |

## Explicit checks (data/osm_checks.json)

| Check | Mode | Expect | Found | Allowed | Status |
|---|---|---|---:|---:|---|
| Vành đai 3 trên cao | motorcycle | forbidden | 0 | 0 | **NOT_FOUND** |
| Vành đai 2 trên cao | motorcycle | forbidden | 0 | 0 | **NOT_FOUND** |
| Vành đai 3 trên cao | bicycle | forbidden | 0 | 0 | **NOT_FOUND** |
| Đinh Tiên Hoàng | motorcycle | allowed | 0 | 0 | **NOT_FOUND** |
| Synthetic Elevated | motorcycle | forbidden | 0 | 0 | **OK (way excluded: closed to all modes)** |

## Known limitations

- Time-conditional rules (`*:conditional`, e.g. weekend walking streets around Hoan Kiem Lake) are ignored.
- Turn restrictions with a via-way are ignored; via-node restrictions are applied to motorcycle, e-bike and bicycle.
- Lane-level rules (motorcycle lanes on large roads) and bans by time of day are not modelled.
- Speeds are a static class-based model, not live traffic.
