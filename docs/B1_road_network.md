# B1 — Road network

## Pipeline

```
OSM (Overpass or Geofabrik extract) ──► build.py ──► data/graph.npz ──► validate.py ──► reports/graph_validation.md
```

```bash
cd backend
python -m cleanroute.graph.osm_download --out data/hanoi_inner.osm          # needs internet
python -m cleanroute.graph.build --osm data/hanoi_inner.osm --out data/graph.npz --note "OSM via Overpass, <date>"
python -m cleanroute.graph.validate --graph data/graph.npz --out reports/graph_validation.md
```

Reproducible alternative: Geofabrik `vietnam-latest.osm.pbf` clipped with
`osmium extract -b 105.770,20.975,105.880,21.085` (the builder reads `.osm`, `.osm.pbf` and `.osm.bz2`).
The build is deterministic and stores the SHA-256 of the input file, the build time and the rules
version in the graph metadata, so every result can be traced to an OSM snapshot.

Study area (`cleanroute/geo.py`): `S 20.975, W 105.770, N 21.085, E 105.880` — Hoan Kiem, Ba Dinh,
Dong Da, Hai Ba Trung, southern Tay Ho, Cau Giay, Thanh Xuan. Change it in one place if the team
agrees a different footprint with Core A.

## Graph model

* **Nodes** = OSM nodes that are junctions or way ends. Shape points stay inside edge geometry.
  Closed ways (roundabouts) are split so there are no self-loop edges.
* **Directed edges**: one per allowed direction of each way segment, with length (haversine over the
  full geometry), OSM way id, road class, street name, polyline, a per-mode bitmask of who may use it,
  per-mode travel time and three sample points (25/50/75 % of length) for PM2.5 lookup.
* **Turn restrictions**: via-node `restriction=no_*|only_*` relations (and `restriction:motorcycle/bicycle`,
  `except=`), applied to motorcycle, e-bike and bicycle. Pedestrians ignore them.
* **Connectivity**: the largest strongly connected component is computed per mode; origin and
  destination snap only to nodes in it (no routes stranded on broken islands).
* Format: compressed `.npz` (numpy arrays + JSON metadata). ~2 MB for 11k nodes, loads in < 0.2 s.

## Access rules per mode (`cleanroute/graph/modes.py`)

| highway | Motorbike | E-bike | Bicycle | Walk |
|---|:-:|:-:|:-:|:-:|
| motorway (expressway) | – | – | – | – |
| trunk … residential, living_street, service, track | ✓ | ✓ | ✓ | ✓ |
| pedestrian, footway, steps, corridor | – | – | – | ✓ |
| path | – | ✓ | ✓ | ✓ |
| cycleway | – | ✓ | ✓ | ✓ |

Tag overrides, most generic first, last one present wins:
motorbike `access → vehicle → motor_vehicle → motorcycle`; bicycle `access → vehicle → bicycle`;
e-bike = bicycle chain then `electric_bicycle`; walk `access → foot`.
`private / no / agricultural / forestry / use_sidepath / emergency` = forbidden;
`motorroad=yes` closes the road to everyone but motorbikes.

One-way: `oneway=yes|-1`, `junction=roundabout` and `oneway:<mode>` overrides. Bicycles and e-bikes
may use `oneway:bicycle=no` and `cycleway=opposite*` contraflow. Pedestrians ignore one-way.
U-turns are forbidden except at dead ends.

Roads closed to all four modes (elevated ring roads tagged `motorcycle=no bicycle=no foot=no`, car-only
expressways) are left out of the graph; their names are kept in the metadata so the validation
report can confirm they were excluded.

## Travel-time model

No live traffic. `time = length / speed(class, mode) + signals × delay`.

| class | Motorbike | E-bike | Bicycle | Walk (km/h) |
|---|---:|---:|---:|---:|
| trunk | 32 | 22 | 15 | 4.8 |
| primary | 27 | 21 | 14 | 4.8 |
| secondary | 25 | 20 | 14 | 4.8 |
| tertiary | 22 | 19 | 13 | 4.8 |
| residential | 18 | 17 | 12 | 4.8 |
| service / living_street | 12 | 12 | 10 | 4.8 |

Caps: motorbike 40, e-bike 25 (legal design limit for e-bikes), bicycle 18, walk 5 km/h. A posted
`maxspeed` caps the speed at 75 % of the limit. Traffic signals add 20 s (15 s walking). `_link`
roads are 10 % slower. These are assumptions to calibrate (e.g. against a sample of GPS traces or a
commercial routing API) before travel-time claims are made; the app always says "estimated".

## Validation (`validate.py`)

The report lists, per mode, edge count, km of network, SCC count and nodes outside the largest SCC;
one-way and contraflow counts; road classes; every vehicle road closed to motorbikes (review list);
excluded named ways; the longest edges (possible missing junctions); and the checks in
`data/osm_checks.json` (e.g. *Vành đai 3 trên cao must be closed to motorbikes*). Those checks are
expectations, not facts: each needs a team member to confirm and fill `verified_by`.

Known gaps, stated in the report: time-conditional rules (Hoan Kiem walking streets on weekend
evenings) are ignored; via-way turn restrictions are ignored; lane rules and time-of-day bans are not
modelled.

## Test cases (`tests/test_graph_build.py`, 30 tests)

Hand-built scenario network (`tests/fixtures/scenario.osm`, synthetic) with known answers:

| Situation | Expected and checked |
|---|---|
| One-way street | motorbike detours; walking uses it backwards |
| `oneway:bicycle=no` | bicycle and e-bike ride contraflow, motorbike does not |
| `motorcycle=no` trunk | motorbike detours, bicycle goes straight |
| Footway shortcut | walking only |
| Motorway, `access=private` | not in the graph at all |
| No-left-turn with `except=bicycle` | motorbike takes the long way, bicycle turns |
| Roundabout | motorbike follows the circulation direction; walking does not have to |
| Island | snapping never lands on a disconnected piece |
| Traffic signal | +20 s on the edge into the signal |
| Determinism / round trip | same input → identical arrays; save + load keeps everything |
| 16 tag combinations | access and direction per mode |

Completion criterion "fastest route between two points without AI/PM2.5" is met: `RoutingEngine.plan`
with no forecast returns the fastest route only (`test_no_forecast_only_fastest`).
