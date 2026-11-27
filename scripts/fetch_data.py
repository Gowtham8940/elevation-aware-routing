"""Download the raw inputs the prototype is built from.

Run once on a machine with internet access. The results are committed under
data/raw/ so `docker compose up` works offline and is reproducible.

    python scripts/fetch_data.py            # all regions
    python scripts/fetch_data.py highline   # one region

Sources
- OpenStreetMap via the Overpass API (ODbL).
- AWS Terrain Tiles ("terrarium" encoding, s3://elevation-tiles-prod). In the
  US these are built from USGS 3DEP bare-earth DEMs; over water they fall back
  to bathymetry. Bare-earth means elevated structures are NOT in the surface.
"""
from __future__ import annotations

import json
import math
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"

# south, west, north, east
REGIONS = {
    "highline": (40.7385, -74.0110, 40.7580, -73.9980),
    "brooklyn_bridge": (40.6990, -74.0060, 40.7150, -73.9845),
}

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
WALK_HIGHWAYS = (
    "footway|path|pedestrian|steps|living_street|residential|unclassified|"
    "tertiary|tertiary_link|secondary|secondary_link|primary|primary_link|"
    "trunk|trunk_link|motorway|motorway_link|service|cycleway|elevator|corridor|track"
)
TERRAIN_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
TERRAIN_ZOOM = 15
USER_AGENT = "elevation-aware-routing-prototype/0.1"


def overpass_query(bbox: tuple[float, float, float, float]) -> str:
    s, w, n, e = bbox
    b = f"{s},{w},{n},{e}"
    return f"""
[out:json][timeout:120];
(
  way["highway"~"^({WALK_HIGHWAYS})$"]({b});
  way["man_made"="bridge"]({b});
  node["highway"="elevator"]({b});
  node["entrance"]({b});
);
(._;>;);
out body;
"""


def fetch(url: str, data: bytes | None = None) -> bytes:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                return resp.read()
        except Exception as exc:  # network flake or Overpass rate limit
            if attempt == 3:
                raise
            wait = 10 * (attempt + 1)
            print(f"  retry in {wait}s ({exc})")
            time.sleep(wait)
    raise RuntimeError("unreachable")


def lonlat_to_tile(lon: float, lat: float, z: int) -> tuple[int, int]:
    n = 2**z
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
    return x, y


def fetch_region(name: str) -> None:
    bbox = REGIONS[name]
    out_dir = RAW / name
    (out_dir / "terrain").mkdir(parents=True, exist_ok=True)

    print(f"[{name}] Overpass")
    body = urllib.parse.urlencode({"data": overpass_query(bbox)}).encode()
    osm = json.loads(fetch(OVERPASS_URL, body))
    osm["bbox"] = bbox
    osm["fetched_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (out_dir / "osm.json").write_text(json.dumps(osm))
    print(f"  {len(osm['elements'])} elements")

    s, w, n, e = bbox
    x0, y0 = lonlat_to_tile(w, n, TERRAIN_ZOOM)
    x1, y1 = lonlat_to_tile(e, s, TERRAIN_ZOOM)
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            path = out_dir / "terrain" / f"{TERRAIN_ZOOM}_{x}_{y}.png"
            if path.exists():
                continue
            path.write_bytes(fetch(TERRAIN_URL.format(z=TERRAIN_ZOOM, x=x, y=y)))
    print(f"  terrain tiles x {x0}-{x1}, y {y0}-{y1}")


if __name__ == "__main__":
    for region in sys.argv[1:] or REGIONS:
        fetch_region(region)
