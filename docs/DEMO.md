# Demo recording script (about 5 minutes)

Before you hit record: run `docker compose up --build`, wait for it to come up
healthy, and open <http://localhost:8000> plus a terminal side by side.

**0:00 Setup (20 s).** Show `docker compose up` finishing and
`curl -s localhost:8000/api/health | jq`. Say: three graphs (standard,
naive 2D, elevation-aware) are built from the same real OSM extract in about
1 s.

**0:20 Enter/exit the High Line (60 s).** In the UI, pick *Enter and leave
the High Line mid-route*.
- Left (standard): the route turns onto 10th Avenue and is on the High Line
  with no stairs. Hover the segments. The top panel says why: OSM way
  277945780 shares nodes with 10th Ave.
- Right: orange stairs at W 16th St, blue deck, stairs/ramp down at 30th St.
  Read the cues aloud: "Take the stairs up to the High Line at West 16th
  Street. You'll climb about 7 m." … "In 80 m, take the stairs or ramp down to
  West 30th Street."
- Profile chart: red is flat at street level; blue steps up ~7 m and stays there.

**1:20 Step-free (30 s).** Switch Profile to `step_free` and click Route. The
standard route is unchanged: it "succeeds" through the bogus junction. The aware
route uses the elevator (pink): "Take the elevator up to the High Line…".

**1:50 Brooklyn Bridge (45 s).** Scenario *Brooklyn Bridge*. Point at the
profile: red dips below 0 m because the DEM reads the East River bed. Blue
climbs to 41 m. Read "You're at the highest point, about 41 m above the river."
Note the purple `bridge` class vs. the generic `path` on the left.

**2:35 A structure that must not be used (40 s).** Scenario *Dumbo, beneath
the Brooklyn Bridge*, with Baseline set to `planar2d`. The naive 2D route climbs
from Dock St onto the promenade overhead. The aware route stays on the street:
"Pass beneath the Brooklyn Bridge Promenade". Then *Overlapping paths are not
connected* for the Manhattan side.

**3:15 Walker on the deck (30 s).** Scenario *Walk along the High Line*.
Standard snaps the walker to W 16th St below and sends them up the stairs.
Aware, with `origin_level=elevated`, stays on the deck the whole way. Switch
Origin level to `auto` and show the warning: in `auto` it assumes street level
and says so.

**3:45 API (45 s).** In the terminal:

```bash
curl -s "localhost:8000/api/route?origin=40.7127,-74.0044&destination=40.6999,-73.9900" | jq '.summary, [.cues[].text]'
curl -s "localhost:8000/api/compare?origin=40.7127,-74.0044&destination=40.6999,-73.9900" | jq 'map_values(.summary.min_elevation_m)'
curl -s localhost:8000/api/data-quality | jq '.vertical_conflicts[0], .unattached_elevators'
```

**4:30 Validation (30 s).** Run `.venv/bin/python -m pytest -q` (24 pass). Open
VALIDATION.md §4: the conflict rule off / `bridge`-only / shipped table. Say
which limitation is still open (untagged *and* unnamed decks) and show scenario
*Missing tags AND names* failing as designed.
