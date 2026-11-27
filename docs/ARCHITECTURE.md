# Architecture and technical decisions

## The shape of the solution: preprocess + postprocess, a thin router in between

```
 OSM extract ─┐                     ┌───────────── preprocessing (structures.py) ─────────────┐
              ├─► walkable ways ──► │ heal levels → split elevators → cut vertical conflicts   │
 DEM tiles  ──┘                     │ → reclassify steep connectors → solve deck elevations    │
                                    │ → label structures → mark underpasses                    │
                                    └──────────────────────────┬───────────────────────────────┘
                                                               ▼
   request ─► level-aware snapping ─► A* with time cost (router.py) ─► path
                                                               ▼
                          classify segments → profile → cues → GeoJSON (describe.py)
```

I chose a **hybrid: heavy graph preprocessing, a stock shortest-path search,
and postprocessing for classification and cues.**

The reasoning: the failures in the brief are failures of the *data* the router
searches (a deck glued to a street, an unusable elevator, a missing tag, a DEM
reading the river bed) and of the *output* (cues with no notion of level). The
search itself is not the problem. Fixing the data once, before the search,
means:

- every engine and every query benefits, including ones I didn't anticipate;
- the fix can be inspected: `/api/data-quality` lists every healed tag, cut
  junction and repaired elevator, with OSM ids, so a human can fix it in OSM
  upstream;
- the router stays a plain weighted graph search, which is exactly what ORS,
  GraphHopper and Valhalla are good at.

### Alternatives I rejected

| option | why not |
|---|---|
| **Postprocess only** (call ORS, then fix the route) | You can relabel a route afterwards, but you can't un-choose it. If ORS walks from 10th Ave onto the deck, rewriting the cues doesn't produce the stairs route. Postprocessing is only good for the description. |
| **Modify the engine's core** (new encoded values and graph logic in ORS/GraphHopper) | A large Java fork to maintain, slow iteration. And most of the logic (healing, conflict detection, elevation solving) is graph-wide, not per-edge, so it doesn't fit the per-way tag parsers these engines expose. |
| **Full 3D / indoor-style model** (every node carries a level, `level`-based routing like Valhalla indoor) | Needs `level` tags that outdoor OSM doesn't have, and the `level` values that do exist conflict with `layer` (High Line elevators are `level=1;3`, the deck is `layer=2`). The data isn't there. |
| **Use a DSM or lidar first returns for everything** | Right for decks, wrong for streets under trees, awnings and the decks themselves (the street under the High Line would read 9 m). You still need to know *which* surface a way is on, which is the topology question. |
| **Run ORS in docker-compose for the baseline** | It needs a PBF and a multi-minute graph build. That's heavy for `docker compose up` on a reviewer's laptop, and the baseline behaviour that matters (shared-node topology, nearest-edge snap, DEM elevation, waytype-only classes) is easy to reproduce faithfully. Production integration is described below. |

## 1. Representing paths across elevations

The graph is OSM topology: nodes, plus edges between consecutive way nodes.
Each edge carries:
- `level`: integer layer. A bridge without a layer is 1, a tunnel is −1.
- `elevated`: on a structure.
- `kind`: `walk | steps | elevator | ramp`.
- `structure`: `elevated` or `bridge`. A deck that spans water is a bridge.
- `structure_name`: the dominant way name of the connected deck, e.g. "High Line".
- `under`: the name of the structure overhead, set for ground edges beneath a deck.
- provenance flags `healed` and `inferred`.

Every node gets an **absolute elevation** (metres, NAVD88-ish). Stairs and
elevators are explicit edges between nodes at different elevations. A deck is
a connected component of elevated walk edges. **An elevator is never a single
node**: it is split into one node per level, joined by a vertical `elevator`
edge, so "same coordinates" never means "same place".

## 2. Preventing invalid connections between levels

Three mechanisms, applied in order:

1. **Shared-node topology only** (never geometry). The `planar2d` baseline shows
   what happens otherwise: 249 false cross-level links in these two small areas.
2. **Vertical-conflict cutting** (`split_conflicts`). At a node where a deck
   *continues through* (≥2 deck edges) and a plain ground way also attaches,
   the ground way is moved to its own node when either:
   - the deck is a real structure there (`bridge` tag or healed bridge), or
   - the layer gap is ≥2, which no single node can bridge.

   Stairs, elevators, ramps and **deck ends** (exactly one deck edge: an
   abutment, where a structure legitimately meets the ground) are left alone.
   On the bundled data this cuts 7 junctions, including the 10th Avenue glue.
   *This rule is the fix described in VALIDATION.md. My first version only
   checked the `bridge` tag and missed the 10th Avenue case, which is
   `layer=2` without `bridge`.*
3. **Level-aware snapping.** A GPS fix doesn't say which level it is on. The
   API takes `origin_level`/`destination_level`. In `auto` it decides between
   the nearest deck candidate and the nearest street candidate with a
   likelihood test: Gaussian GPS error (σ = 5 m) and a prior that 30% of
   walkers near a structure are on it. Ties go to the street, because the
   failure is safe: you get a street route plus a warning, never "walk along
   the bridge" when you're under it. Tuned on 9,275 simulated street fixes and
   3,140 deck fixes (VALIDATION.md §3).

## 3. Legitimate entry and exit points

A level change is legitimate only through:
- a `highway=steps` edge;
- an elevator edge (split per level, or repaired: free-floating elevator nodes
  within 20 m of a deck and 30 m of a street are attached and flagged `inferred`;
  subway and private elevators are excluded);
- a ramp (`incline`, `footway=ramp`, `ramp=yes`);
- a deck end (abutment);
- an **inferred connector**: an elevated footway that reaches the ground at a
  20–40% slope is almost certainly stairs or a ramp mapped as a footway. It is
  reclassified as a transition ("Take the stairs or ramp…") and flagged.

Anything else that would join levels has already been cut. Profiles then
decide which transitions a walker may use: `step_free` forbids steps and
penalises grades over 8.33% (ADA).

## 4. Elevation profile

- **Ground nodes**: bare-earth DEM, bilinear. Over water it is clamped to ≥1 m
  (piers). Tunnel-only nodes are terrain − 4 m per layer.
- **Deck nodes**: solved per deck component as a screened Laplace problem:

  minimise Σ_edges (eᵢ − eⱼ)² / Lᵢⱼ + Σ_nodes mᵢ (eᵢ − pᵢ)² / ℓ²

  with **hard controls** fixed:
  - abutments (= terrain there);
  - OSM `ele` tags;
  - the stair rise where a full chain of flights down to the street all have
    `step_count` (0.17 m per step);
  - `man_made=bridge` + `height`, applied at the middle of the water crossing
    for structures that span water;
  - optional surveyed points in `data/structure_controls.json`.

  The **prior** is pᵢ = max(terrain, 0) + 4.5 m × layer. With strong controls
  (`ele`, `height`, surveyed) the prior is dropped (ℓ = ∞), which gives linear
  interpolation between controls along the deck. Otherwise ℓ = 60 m: the deck
  holds its prior height and blends into abutments over ~60 m. Each component
  is solved exactly with a dense linear solve, in milliseconds at this size.
- **Stairs/ramp interiors**: harmonic interpolation between their known ends.

Results: the High Line deck sits at a median ≈9 m above the street (published
≈30 ft). The Brooklyn promenade rises from 9.6 m (Centre St) to 41 m at
midspan. On the Manhattan Bridge, the only deck with surveyed `ele` tags,
the solved range is 12–45.5 m.

Why not just "terrain + 4.5 × layer" everywhere? It gets the High Line roughly
right and the Brooklyn Bridge badly wrong (18 m instead of 41 m), and it has a
step at every abutment. Why not linear interpolation between abutments? The
High Line has almost no abutments: it would sag to street level along its
whole length.

## 5. Segment classification

Per edge, then merged into segments by (class, name, overhead structure):

| class | rule |
|---|---|
| `elevator` / `stairs` | edge kind |
| `bridge` | deck component with >50 m over water |
| `elevated-path` | any other deck |
| `underpass` | ground edge passing beneath a deck or a non-walkable bridge (split ±7 m around the crossing), or `tunnel`, `covered=yes`, `layer<0` |
| `ramp` | tagged ramp, or an inferred steep connector |
| `crossing` | `footway=crossing` |
| `path` / `street` | footway/path/pedestrian vs. everything else |

Postprocessing folds sidewalk slivers under 8 m and merges stair flights
separated by landings, so a walker hears "the stairs" once.

## 6. From route to audio cues

Cues are generated from **transitions in the segment sequence**, never from
per-route text:

- **street → stairs/elevator/ramp → deck**: "Take the stairs up to the High
  Line at West 16th Street. You'll climb about 7 m." The street name is the
  nearest named road to the *bottom* of the transition.
- **deck → transition → street**: a heads-up before the exit ("In 80 m, take
  the stairs down to West 30th Street.") and then the instruction itself.
- **street → deck at grade**: "Continue onto the Brooklyn Bridge Promenade. The
  path climbs gradually ahead, about 10 m over the next 330 m." The grade is
  described in words (gently / gradually / steadily / steeply).
- **long deck**: "Stay on the High Line for 1.2 km (about 15 min)." At a high
  point with real climb on both sides: "You're at the highest point, about
  41 m above the river. The path descends gradually from here."
- **under a structure**: "Pass beneath the High Line."
- **depart/arrive** say which level you're on ("Start on the High Line, about
  7 m above the street"; "You have arrived, at street level").
- Turns come from bearing changes; cues within 10 m of a more important one
  are dropped (stairs beat the underpass you walk through to reach them).

The baseline produces what a stock engine gives you: "Turn left onto
footway", "Continue onto High Line", with no levels.

## 7. Integration with an existing routing engine

The prototype runs its own A* over the preprocessed graph to keep
`docker compose up` light. A production path with ORS or GraphHopper:

1. **Preprocess to OSM.** Write the healed and split graph back as an OSM PBF:
   - add `bridge`/`layer` on healed ways;
   - split conflict nodes into two nodes, which removes the bogus junctions;
   - split elevator nodes into a short `highway=elevator` way between per-level
     nodes, and add the repaired elevators;
   - write `ele=*` on every node from the elevation solve.

   ORS reads `ele` from OSM nodes when it's present, in place of the DEM, so
   profiles and ascent/descent come out right with no engine change.
2. **Weighting.** Most of `edge_cost` maps to stock options (`avoid_features:
   steps`, wheelchair profile limits). Elevator wait and stair climb cost need
   a custom weighting or a GraphHopper custom model on `highway`.
3. **Postprocess.** Request `extra_info: osmid` (or match the geometry back to
   way ids), then run `describe.py` over the returned way sequence. That
   produces the classification, profile and cues.
4. **Snapping.** Snap level-aware *before* calling the engine and pass the
   snapped coordinate. The engine's own nearest-edge snap then has only one
   candidate.

## 8. Data quality and limitations

| issue | handling | remaining limitation |
|---|---|---|
| missing `bridge`/`layer` | chain healing: same-name runs between deck ways; unnamed runs enclosed by deck | untagged *and* unnamed ways that also touch a sidewalk can't be told from a sidewalk (scenario `degraded-tags-and-names`); a misspelled name ("Brookyln") defeats the same-name rule |
| deck glued to street | vertical-conflict cutting | a glue at a deck end looks like an abutment and is kept |
| elevators unattached or single-node | split per level; attach within 20/30 m | attachment is a guess; no live status (the 16th St elevator) |
| `step_count` on one flight | used only when the whole chain to the street is counted | most stairs have no count, so the deck height comes from the layer prior (±2–3 m) |
| footway that is really stairs | steep-connector reclassification | stairs vs. ramp unknown; matters for step-free (we let step-free use it, with a warning) |
| DEM bathymetry, sub-pixel decks | ground only; decks solved separately; clamp ≥1 m | Hudson Yards platform: DEM may not reflect the plaza level |
| `height` on `man_made=bridge` | read as deck clearance at the middle of the water crossing | semantics not standardised; the profile between controls is linear, not the true curve of a suspension deck |
| GPS level ambiguity | likelihood snap + explicit level | a single fix can't settle it; production should use trajectory, barometer and context |
