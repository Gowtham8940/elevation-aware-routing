import time, sys
sys.path.insert(0, '.')
from pathlib import Path
from app import osm as O, terrain as T, graph as G, structures as S
t = time.time()
regions = ["highline", "brooklyn_bridge"]
d = O.load(Path("data/raw"), regions)
ter = T.Terrain([Path("data/raw") / r / "terrain" for r in regions])
g = S.build_aware(d, ter, Path("data/structure_controls.json"))
print("aware", round(time.time() - t, 2), g.stats())
for k, v in g.report.items():
    print("==", k, len(v))
    for x in v[:int(sys.argv[1]) if len(sys.argv) > 1 else 12]:
        print("   ", x)
p = G.build_base(d, ter, "planar2d"); G.set_terrain_elevation(p)
print("planar crossings", G.planarize(p, ter), round(time.time() - t, 2), len(p.report["planar_cross_level_links"]))
