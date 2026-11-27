import sys
sys.path.insert(0, '.')
from app.engine import Engine
from app.router import RouteRequest
E = Engine()
def brief(o, d, **kw):
    out = []
    for m in ["standard", "planar2d", "elevation_aware"]:
        r = E.try_route(RouteRequest(o, d, mode=m, **kw))
        if "error" in r:
            out.append(f"  {m:16s} ERR {r['error']}"); continue
        s = r["summary"]
        out.append(f"  {m:16s} {s['distance_m']:7.0f}m max={s['max_elevation_m']:5.1f} {s['length_by_class_m']} structs={s['structures_used']} W={r['warnings'][:1]}")
        if m != "elevation_aware":
            segs = [(x['class'], x['name'], round(x['length_m'])) for x in r['segments']]
            out.append("     " + " > ".join(f"{c}:{n}:{l}" for c, n, l in segs)[:600])
    return "\n".join(out)
cases = {
 "HL deck origin over W20th (auto)": ((40.74575, -74.00560), (40.75270, -74.00160), {}),
 "street under HL -> street under HL (10th Av 17th->W 20th)": ((40.74380, -74.00660), (40.74610, -74.00500), {}),
 "Chelsea Mkt -> Vessel prefer elevated": ((40.74240, -74.00480), (40.75380, -74.00220), {"prefer": "elevated"}),
 "Chelsea Mkt -> Vessel step_free elevated": ((40.74240, -74.00480), (40.75380, -74.00220), {"prefer": "elevated", "profile": "step_free"}),
 "Pearl St under BB -> Water St": ((40.70890, -74.00180), (40.70760, -74.00050), {}),
 "Dumbo under bridge Washington St -> Old Fulton": ((40.70300, -73.98960), (40.70250, -73.99380), {}),
 "HL on deck -> 10th Ave below (elevated origin)": ((40.74400, -74.00700), (40.74420, -74.00610), {"origin_level": "elevated"}),
}
for k, (o, d, kw) in cases.items():
    print("##", k, kw); print(brief(o, d, **kw))
