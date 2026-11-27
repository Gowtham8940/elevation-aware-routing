# Research and investigation

Everything marked *observed* comes from the extract bundled in `data/raw`
(Overpass, fetched 2026-11-27) and can be reproduced with
`curl localhost:8000/api/data-quality` or `scripts/validate.py`.

## 1. How OSM represents vertical structure

OSM is a 2D dataset with a few tags that describe the third dimension. None of
them is a height.

| tag | what it means | what it does *not* mean |
|---|---|---|
| `bridge=yes/viaduct/covered/...` | the way is carried by a structure | how high, or what it spans |
| `layer=n` | relative stacking order where ways cross, mainly for rendering. A bridge without a layer is layer 1 by convention. | metres, floors, or "connected/not connected" |
| `level=n` | floor number, used for indoor mapping | anything outdoors. On the High Line the elevators carry `level=1;3` while the deck is `layer=2`. Mixing the two tags breaks naive logic. |
| `ele=n` | elevation in metres (usually above sea level) | almost never present on footways: **0 nodes** on the High Line, **12 nodes** on the Manhattan Bridge, and those are the only deck `ele` values in the extract |
| `incline=up/down/x%` | direction or steepness of a slope | it is rarely a number. 97 ways in the High Line extract have `incline`, and all of them say only `up`/`down`. |
| `highway=steps` + `step_count` | a flight of stairs; with the count you can estimate the rise (≈0.17 m per step) | a staircase. Multi-flight stairs are mapped flight by flight with landings in between. Only **13 of 98** steps ways in the High Line extract have `step_count`. |
| `highway=elevator` (node or way) | an elevator, joining whatever ways share the node | which levels it joins. That has to be inferred from the layers of the attached ways. |
| `man_made=bridge` (area) | outline of the bridge structure; may carry `height` | which ways it carries. The Brooklyn Bridge outline has `height=41` and `bridge=suspension`; we read this as deck clearance (≈ the published 127 ft / 39 m clearance at midspan) |
| `tunnel=*`, `covered=*` | below-grade or roofed | |

**Connectivity is purely topological.** Two ways are connected if and only if
they share a node. Crossing geometry without a shared node means "one passes
over the other". Routers built on OSM (ORS, GraphHopper, OSRM, Valhalla) respect
this, so a correctly mapped viaduct is *not* connected to the streets it crosses.
The problems are:

1. **Mapping errors**: a shared node where there should be none.
2. **Missing tags**: no way to tell a deck from a sidewalk.
3. **Snapping**: a GPS fix has no level, and the nearest line may be the wrong one.
4. **Elevation**: nothing in OSM says how high the deck is.

## 2. What the real data looks like

### High Line (50 ways named "High Line")

| tagging | ways |
|---|---|
| `bridge=yes`, `layer=2` | 26 |
| `bridge=viaduct`, `layer=2` | 16 |
| `bridge=covered` + `covered=building_passage`, `layer=1` (passes through buildings) | 2 |
| `bridge=yes`, `layer=1` | 2 |
| `layer` only, no `bridge` | 2 |
| **no `bridge`, no `layer`** | 2 |

Findings (observed):

- **Way 277945780** (`highway=pedestrian`, `layer=2`, no `bridge`): a plaza on the
  deck near W 17th St that **shares two nodes with 10th Avenue** (way 194923800),
  the street below. Every OSM-topology router can walk you straight between the
  deck and 10th Ave here. This is the cause of the baseline failures in
  `highline-enter-exit` and `highline-step-free`.
- **Elevators 5208498559 and 5208498560** (14th–16th St and 23rd St area) are lone
  nodes attached to no way, so no router can use them. Elevator 2823300832 joins
  the deck (`layer=2`) to a `layer=-1` passage. Elevator 2823833584 (30th St) is
  properly joined.
- At the **north end** (way 277945778, `layer=1`, no `bridge`) the path comes down
  to grade at 34th St. That matches the published at-grade, accessible entrance
  at 34th St & 12th Ave. So "`layer=1` meets a street" is not always an error.
- Stairs are mapped as several flights with landings. Way 277885769
  (`step_count=27`) is one flight of a longer stair. Using its count alone would
  put the deck at 4.6 m above the street instead of ≈9 m.
- Way 1203138824 (`bridge=yes`, 8.7 m) joins the Spur to the Hudson Yards plaza.
  The plaza is itself a platform over the rail yards, which a bare-earth DEM
  cannot see.
- Published access points: stairs at Gansevoort, 14th, 16th, 17th/18th, 20th,
  23rd, 26th, 28th, 30th; elevators at Gansevoort, 14th, 23rd, 30th (and
  historically 16th); at-grade at 34th St. In Nov 2025 Community Board 4
  corresponded with the High Line about a planned closure of the **16th St
  elevator and stairs**. OSM has no live status, so a router has no way of
  knowing whether a mapped elevator works today.

### Brooklyn Bridge (promenade: 26 ways named "Brooklyn Bridge Promenade", 7 named "Brookyln Bridge Promenade")

- Main span is `bridge=yes`, `layer=4` (above the roadway, `layer=3`, `foot=no`).
  The approaches are `layer=1`/`3`. **12 correctly named promenade ways and 7
  misspelled ones have no `bridge`/`layer` at all.** The misspelling ("Brookyln")
  is in OSM and defeats name-based matching.
- `man_made=bridge` outline 375157262: `bridge=suspension`, `height=41`, `layer=3`.
- The roadway is `highway=trunk`, `foot=no`, and the bike path `foot=no`. All
  stock foot profiles exclude them correctly.
- Under the Manhattan approach, Rose St, Frankfort St, Pearl St and Water St
  pass beneath the structure. In Dumbo, Front St, Dock St, Water St and Old
  Fulton St do. Both are good places to test "must not use the structure".

### Sources I trust and why

| source | trust | why |
|---|---|---|
| OSM topology (shared nodes) | high, after validation | it is what every router uses; errors are local and detectable |
| OSM `bridge`, `layer` | medium | mostly right, but missing on a meaningful minority of ways (~8% of the High Line, 19 of 33, ~58%, of promenade ways) |
| OSM `step_count`, `ele`, `height` | medium-low | sparse; `height` semantics are ambiguous |
| USGS 3DEP bare earth (via AWS Terrain Tiles) | high for streets | lidar-derived, metre-level vertical accuracy at street level; useless for decks by design |
| Published structure facts (NYC Parks / the High Line, NYC DOT, Wikipedia for clearance) | medium | good for sanity checks, not machine-readable, can be stale (the 16th St elevator) |

## 3. Routing engines

| engine | what it gives you here | what it lacks |
|---|---|---|
| **openrouteservice** (GraphHopper fork) | `foot-walking`, `foot-hiking` and `wheelchair` profiles; `avoid_features: steps`; elevation from a global DEM (SRTM/CGIAR, GMTED) with ascent/descent; `extra_info` per segment (`steepness`, `waytype`, `waycategory`, `surface`, `osmid` where available) | no notion of level: a single node is a single elevation. The DEM is sampled along the line, so bridges read the river bed. Instructions don't mention stairs, elevators or levels. No custom weighting without forking. Snapping is nearest-edge. |
| **GraphHopper** | custom models (JSON) can weight `road_environment == BRIDGE/TUNNEL`, `max_slope`, `average_slope`; elevation from SRTM/CGIAR/GMTED | same elevation model; layer is not an encoded value by default; no level-change instructions |
| **Valhalla** | pedestrian costing with `step_penalty`, `elevator_penalty`, hill weighting; elevation from DEM tiles; reads `highway=elevator` and indoor tags | same DEM problem on bridges; level reasoning is built for indoor `level`, not outdoor `layer` |
| **OSRM** | very fast, Lua profiles | elevation needs external data; least flexible for this problem |

Conclusion: **no stock engine models "this footway is 9 m above that street"**.
All of them inherit topology errors from OSM, read bridge elevations from a
terrain DEM, and produce cues with no level semantics. The work needed is in
the data (graph preprocessing) and in the output (classification and cues). The
search itself (shortest path with a cost function) is a solved problem, and any
of these engines can run it. See ARCHITECTURE.md for how that shapes the design.

## 4. Elevation data

| source | resolution | what it measures | fit for decks |
|---|---|---|---|
| SRTM v3 (1″) | ~30 m | radar surface (partly penetrates; city blocks blur) | no: a 9 m wide viaduct is sub-pixel; river values for bridges |
| Copernicus GLO-30 | ~30 m | DSM (surface incl. buildings) | no: picks up buildings either side, still sub-pixel |
| USGS 3DEP 1/3″ / 1/9″ (via AWS Terrain Tiles) | ~10 m / ~3 m (3.6 m px at z15 here) | **bare earth**: bridges and viaducts removed | correct for streets; for decks it gives the ground *under* them, by design |
| NYC 1-ft DEM (2017 LiDAR, NYC Open Data) | 0.3 m | bare earth | same as 3DEP, finer |
| NYC 2017 LiDAR point cloud | ~8 pts/m² | first returns include decks; ASPRS class 17 is "bridge deck" when classified | the right production source for deck heights: sample first/bridge-deck returns along the deck centreline |

What the bundled DEM does on the routes (observed):
- Along the Brooklyn Bridge promenade it drops to **−2.4 m** (East River
  bathymetry) where the real deck is ≈40 m up.
- Along the High Line it reads street level, 1–5 m, where the deck is ≈9–12 m.
- 1,406 walkable ground nodes (piers, esplanades) sample below 0 m, so the
  walking surface is clamped to ≥1 m.

So terrain elevation is the right answer for ground nodes and the wrong answer
for every elevated node. Deck heights have to come from somewhere else: OSM
tags, structure facts, or lidar first returns. See ARCHITECTURE.md §4.
