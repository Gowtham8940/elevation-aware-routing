"""Quick CLI: python scripts/try_route.py lat,lon lat,lon [mode] [prefer] [profile] [olevel] [dlevel]"""
import sys
sys.path.insert(0, '.')
from app.engine import Engine
from app.router import RouteRequest

def show(r):
    if "error" in r:
        print("ERR", r["mode"], r["error"]); return
    s = r["summary"]
    print(f'--- {r["mode"]} prefer={r["request"]["prefer"]} profile={r["request"]["profile"]} dist={s["distance_m"]} dur={s["duration_s"]} asc={s["ascent_m"]} max={s["max_elevation_m"]} min={s["min_elevation_m"]}')
    print("    classes", s["length_by_class_m"])
    for w in r["warnings"]:
        print("  W:", w)
    for c in r["cues"]:
        print(f'  {c["distance_m"]:7.0f}  [{c["type"]}] {c["text"]}')

if __name__ == "__main__":
    E = Engine()
    o = tuple(map(float, sys.argv[1].split(","))); d = tuple(map(float, sys.argv[2].split(",")))
    a = sys.argv[3:] + [None] * 5
    modes = [a[0]] if a[0] else ["standard", "planar2d", "elevation_aware"]
    for m in modes:
        show(E.try_route(RouteRequest(o, d, mode=m, prefer=a[1] or "none", profile=a[2] or "walk",
                                      origin_level=a[3] or "auto", destination_level=a[4] or "auto")))
