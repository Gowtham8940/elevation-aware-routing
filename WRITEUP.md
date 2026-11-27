# Elevation-aware pedestrian routing: engineering write-up

## The problem as I understand it

A turn-by-turn walking app has to know not just *where* a path is but *which
surface* it is on. On the High Line and the Brooklyn Bridge, a deck and a
street occupy the same 2D coordinates 9 to 40 m apart. Elevation data alone
doesn't fix this. The failure is a chain:

1. **Topology**: is this junction real?
2. **Snapping**: which level is the walker on?
3. **Elevation**: how high is the deck?
4. **Language**: can the route be *said*: "take the stairs up to the High Line at West 16th Street"?

A wrong answer at any step produces a route that can't be walked.

Assumptions:
- OSM is the base network and is mostly right.
- A walker may tell us their level (or the app infers it), but we can't rely on it.
- Cues are for audio, so they must name the physical action (stairs, elevator, climb) and the place.
- A demo-sized area (two ~1.5 km² extracts) is enough, as long as nothing is hardcoded per route.

## What the research found

Details and sources are in [docs/RESEARCH.md](docs/RESEARCH.md).

- **OSM encodes order, not height.** `layer` is a stacking order and
  `level` is for floors (High Line elevators say `level=1;3`, the deck
  `layer=2`). `ele` is absent on every High Line node, and `incline` is never
  a number here. Connectivity is shared nodes only, so a correctly mapped
  viaduct is fine in every engine. The trouble is in the exceptions:
  - **Way 277945780**, a `layer=2` deck plaza, shares two nodes with **10th
    Avenue** below.
  - **Two High Line elevators are lone nodes** attached to nothing.
  - 8% of High Line ways and 58% of promenade ways lack `bridge`/`layer`.
  - Seven promenade ways are named "Brookyln".
  - `step_count` is on 13 of 98 stairs, sometimes on one flight of a multi-flight stair.
- **Engines.** ORS/GraphHopper/Valhalla all route on shared-node topology,
  snap to the nearest edge on any level, and take elevation from a terrain
  DEM. Valhalla has elevator and step penalties; GraphHopper custom models can
  weight bridges. None knows that a footway is 9 m above a street, and none
  produces level-change instructions outdoors.
- **Elevation.** Bare-earth DEMs (USGS 3DEP; I used AWS Terrain Tiles at
  3.6 m/px) are right for streets and wrong for decks *by design*: the
  promenade profile reads **−2.4 m** (river bed) at midspan. SRTM/Copernicus
  are too coarse (30 m) for a 9 m wide viaduct. The production source for
  decks is the NYC 2017 LiDAR point cloud (first returns / bridge-deck class).

Trust order: OSM topology after validation, then 3DEP for ground, then OSM
structure tags, then published facts as sanity checks. Published facts go
stale: the 16th St elevator my step-free route uses was the subject of a
closure letter in Nov 2025.

## Architecture

Details and rejected alternatives are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

I chose **preprocess the graph, keep the search stock, postprocess the
output.** The failures live in the data and in the cues, not in Dijkstra.
Postprocessing alone can't un-choose a route through a bogus junction, and
forking an engine's core is a lot of Java for logic that is graph-wide
anyway. The preprocessing:

- **Chain healing** of missing `bridge`/`layer`: same-name runs sandwiched by
  deck ways, and unnamed runs enclosed by deck.
- **Vertical-conflict cutting**: a ground way attached where a deck *passes
  through* is detached. Deck ends (abutments), stairs, elevators and ramps are
  kept.
- **Elevators split per level**, plus unattached ones attached and flagged.
- **Steep-connector detection**: a "footway" reaching the ground at 30% is
  really stairs or a ramp.
- **Deck elevation solved as a screened Laplace problem.** Abutments, `ele`,
  complete stair `step_count` chains and the bridge `height` tag are hard
  controls; a layer-based prior fills the gaps. Ground stays on the DEM.
- **Structure labels** (bridge if it spans water) and **underpass marking**
  where a ground way crosses beneath a deck.

At query time:
- **Snapping is level-aware.** It takes an explicit level, or in `auto` uses a
  likelihood test biased toward the street, because a street walker put on a
  deck gets an impossible route.
- **A\*** uses Tobler walking speed, stair and elevator costs, a `step_free`
  profile and an optional `prefer=elevated` for scenic routing.
- **Cues** come from transitions in the segment sequence:
  - "Take the stairs up to the High Line at West 16th Street. You'll climb about 7 m."
  - "Continue onto the Brooklyn Bridge Promenade. The path climbs gradually ahead, about 10 m over the next 330 m."
  - "You're at the highest point, about 41 m above the river."
  - "In 80 m, take the stairs down to West 30th Street."
  - "Pass beneath the Brooklyn Bridge Promenade."

The prototype runs its own A\* so `docker compose up` stays light. Production
would write the healed graph and solved `ele` back to a PBF for ORS (which
reads node `ele`), snap level-aware before calling it, and run the same
describer over the returned way ids.

## Results

[docs/VALIDATION.md](docs/VALIDATION.md) has the details.

- **Scenarios**: 8 scenarios against real data; **7/7 pass, plus 1 designed
  failure**. Every baseline failure they document is reproduced automatically.
- **Snapping**: nearest-edge snapping picks the wrong level for **21%** of
  simulated GPS fixes on the High Line and **13%** of street fixes near a deck.
  Level-aware snapping is at **0%** for both when the level is known, and at
  **0%** street→deck in `auto`.
- **The fix**: the 10th Avenue glue. My first rule required a `bridge` tag and
  missed it (the plaza is only `layer=2`). Adding "layer gap ≥2" cuts it. Before:
  the route enters the High Line from 10th Ave and the deck sags to 0 m. After:
  "Take the stairs (or, step-free, the elevator) up to the High Line at West
  16th Street."
- **Still wrong**:
  - untagged *and* unnamed deck ways that touch a sidewalk;
  - elevator status is not live;
  - stairs vs. ramp on one inferred connector;
  - deck heights are ±2–3 m estimates where OSM has no stair counts;
  - `auto` can't know a deck walker is on the deck.

## What I'd do next

1. Sample NYC LiDAR first returns along deck centrelines to replace the layer prior with measured heights.
2. Write the healed graph back to OSM-format for ORS, and file the found errors (the 10th Ave glue, the unattached elevators, the "Brookyln" typo) as OSM notes.
3. Add live elevator availability.
4. Infer the walker's level from trajectory continuity, not a single fix.
5. Add a geometric check: ways inside a `man_made=bridge` outline, or over other streets' centrelines, for untagged decks.
