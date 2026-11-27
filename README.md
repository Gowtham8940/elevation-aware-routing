# Elevation-aware pedestrian routing: High Line and Brooklyn Bridge

A prototype that routes pedestrians across vertically separated paths correctly
and explains level changes in spoken cues. It runs three routers over the same
real OpenStreetMap data, so you can see side by side what goes wrong without
level awareness and what this approach does instead:

| mode | what it is |
|---|---|
| `standard` | OSM topology as ORS / GraphHopper use it: ways join only at shared nodes, nearest-edge snapping on any level, elevation sampled from a terrain DEM, generic turn cues. |
| `planar2d` | A naive 2D network where every geometric crossing is a junction, as you get from line geometry or GIS centrelines. It shows why topology matters. |
| `elevation_aware` | This project. Healed level tags, cut vertical conflicts, per-level elevators, a structure elevation model, level-aware snapping, segment classes and level-change cues. |

**Demo video:** [docs/media/demo.mp4](docs/media/demo.mp4) (4 min, narrated; subtitles in [demo.srt](docs/media/demo.srt)). It was recorded automatically from the running app by [demo/record.mjs](demo/record.mjs); to regenerate it, run `npm install && npm run record` in `demo/` while the app is running.

Docs:
- [WRITEUP.md](WRITEUP.md): the 2-page engineering write-up
- [docs/RESEARCH.md](docs/RESEARCH.md): OSM tagging, routing engines, elevation data, what the real data looks like
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): design, decisions and rejected alternatives
- [docs/VALIDATION.md](docs/VALIDATION.md): scenarios, failure analysis, the fix
- [docs/DEMO.md](docs/DEMO.md): script for the demo recording

## Run it

```bash
docker compose up --build
```

Then open <http://localhost:8000>. Startup takes a few seconds: the image ships
the raw OSM extract and terrain tiles (about 5 MB), and the three routing graphs
are built from them on startup in about 1 s. No other configuration and no
network access are needed. The map background tiles do load from
openstreetmap.org in the browser.

Without Docker:

```bash
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn app.api:app --port 8000
```

## The comparison page

<http://localhost:8000> shows the baseline on the left and the elevation-aware
route on the right, on synced maps. Below them is one elevation profile chart
with both routes plus the terrain. Segments are coloured by class (street,
path, crossing, stairs, ramp, elevator, elevated-path, bridge, underpass).
Each side lists its cues.

- Pick a **scenario** from the dropdown. The panel at the top then shows what the
  scenario checks, whether it passed, and the baseline failure it reproduces.
- Or **click the map** twice (origin, then destination) to route anywhere in the
  two extracts. Use the dropdowns for `prefer`, `profile` (`step_free`) and the
  origin/destination level.
- Switch **Baseline** between `standard` and `planar2d`.

A direct link to one scenario: `http://localhost:8000/?scenario=brooklyn-bridge`

## API

Interactive docs: <http://localhost:8000/docs>

### `GET /api/route`

| param | values | default |
|---|---|---|
| `origin`, `destination` | `lat,lon` | required |
| `mode` | `standard`, `planar2d`, `elevation_aware` | `elevation_aware` |
| `profile` | `walk`, `step_free` | `walk` |
| `prefer` | `none`, `elevated` (scenic: favour the High Line), `ground` | `none` |
| `origin_level`, `destination_level` | `auto`, `ground`, `elevated` | `auto` |

The response contains:
- `route`: GeoJSON FeatureCollection, with one LineString per classified segment and one Point per cue
- `segments`: class, name, length, start/end elevation, OSM way ids
- `elevation_profile`: a point every ~10 m with `distance_m`, `elevation_m`, `terrain_m` and `class`
- `cues`: `distance_m`, `lat`, `lon`, `type`, `text`
- `summary`: distance, time, ascent/descent, length by class, stairs, elevators, structures used
- `warnings`: snapping ambiguity, and any inferred data used on the route

```bash
# Gansevoort St to W 30th St, preferring the High Line
curl -s "http://localhost:8000/api/route?origin=40.7393,-74.0081&destination=40.7522,-74.0009&mode=elevation_aware&prefer=elevated" | jq '.cues[].text'

# The same in the baseline
curl -s "http://localhost:8000/api/route?origin=40.7393,-74.0081&destination=40.7522,-74.0009&mode=standard" | jq '.cues[].text'

# Brooklyn Bridge, Manhattan to Brooklyn: summary and cues
curl -s "http://localhost:8000/api/route?origin=40.7127,-74.0044&destination=40.6999,-73.9900" | jq '{summary, cues: [.cues[].text]}'

# A walker standing ON the High Line (level known) vs. auto
curl -s "http://localhost:8000/api/route?origin=40.74334,-74.00693&destination=40.7529,-74.0020&origin_level=elevated&destination_level=elevated" | jq '.summary.length_by_class_m'

# Step-free: elevators only
curl -s "http://localhost:8000/api/route?origin=40.7424,-74.0048&destination=40.7538,-74.0022&prefer=elevated&profile=step_free" | jq '[.cues[].text]'

# POST works too
curl -s -X POST localhost:8000/api/route -H 'content-type: application/json' \
  -d '{"origin":[40.7127,-74.0044],"destination":[40.6999,-73.9900],"mode":"standard"}' | jq .summary

# Every mode side by side
curl -s "http://localhost:8000/api/compare?origin=40.7127,-74.0044&destination=40.6999,-73.9900" | jq 'map_values(.summary.max_elevation_m)'

# Validation scenarios
curl -s localhost:8000/api/scenarios | jq '.[].id'
curl -s localhost:8000/api/scenarios/highline-enter-exit | jq '{passed, checks, baseline_failure}'

# What preprocessing found in OSM (healed tags, cut junctions, repaired elevators, ...)
curl -s localhost:8000/api/data-quality | jq '{healed: (.healed_ways|length), conflicts: .vertical_conflicts, decks: .deck_components}'
```

## Tests and validation

```bash
.venv/bin/python -m pytest -q                                 # 24 tests: scenarios, graph invariants, API
.venv/bin/python scripts/validate.py > docs/validation_output.md   # regenerates every number in VALIDATION.md
```

Inside the container:

```bash
docker compose exec router python -c "from app.scenarios import *; from app.api import engine; print([ (s['id'], evaluate(engine,s)['passed']) for s in SCENARIOS])"
```

## Data

`data/raw/<region>/osm.json` is an Overpass extract fetched 2026-11-27 (ODbL,
© OpenStreetMap contributors). `data/raw/<region>/terrain/*.png` are AWS
Terrain Tiles (terrarium encoding, zoom 15, about 3.6 m per pixel here, from USGS
3DEP in the US). To refresh, or to add another area, edit `REGIONS` in the
script and run:

```bash
.venv/bin/python scripts/fetch_data.py
```

`data/structure_controls.json` holds optional surveyed elevation control points.
It is empty by default: deck heights come from OSM tags.

## Layout

```
app/
  osm.py          load Overpass JSON, foot-access rules
  terrain.py      terrarium DEM sampling
  graph.py        graph model, base builder, planar 2D baseline
  structures.py   the elevation-aware preprocessing pipeline
  router.py       level-aware snapping, A* with per-mode cost models
  describe.py     segment classes, elevation profile, cue generation
  engine.py       builds the three graphs, answers requests
  scenarios.py    validation scenarios, checks, snapping audit
  api.py          FastAPI
web/index.html    comparison page (Leaflet, no build step)
scripts/          fetch_data.py, validate.py, try_route.py, probe.py
tests/            pytest
```
