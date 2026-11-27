"""Builds the three graphs once at startup and answers route requests."""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import graph as G
from . import structures
from .describe import Describer
from .osm import load
from .router import NoRoute, RouteRequest, Router
from .terrain import Terrain

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("DATA_DIR", ROOT / "data"))
REGIONS = ["highline", "brooklyn_bridge"]
MODES = ("standard", "planar2d", "elevation_aware")

MODE_INFO = {
    "standard": "OSM topology as a stock engine (ORS/GraphHopper) uses it: ways join only at shared "
                "nodes, nearest-edge snapping on any level, terrain-only elevation, generic turn cues.",
    "planar2d": "Naive 2D network: every geometric crossing becomes a junction regardless of layer, "
                "as with a graph built from line geometry. Shows why topology matters.",
    "elevation_aware": "Healed levels, vertical-conflict splitting, per-level elevators, structure "
                       "elevation model, level-aware snapping, segment classes and level cues.",
}


class Engine:
    def __init__(self, data_dir: Path = DATA, osm=None):
        t0 = time.time()
        self.osm = osm or load(data_dir / "raw", REGIONS)
        self.terrain = Terrain([data_dir / "raw" / r / "terrain" for r in REGIONS])

        std = G.build_base(self.osm, self.terrain, "standard")
        G.set_terrain_elevation(std)
        planar = G.build_base(self.osm, self.terrain, "planar2d")
        G.set_terrain_elevation(planar)
        G.planarize(planar, self.terrain)
        aware = structures.build_aware(self.osm, self.terrain, data_dir / "structure_controls.json")

        self.graphs = {"standard": std, "planar2d": planar, "elevation_aware": aware}
        self.routers = {m: Router(g, aware=(m == "elevation_aware")) for m, g in self.graphs.items()}
        self.describers = {m: Describer(g, self.routers[m], self.terrain, aware=(m == "elevation_aware"))
                           for m, g in self.graphs.items()}
        self.build_seconds = round(time.time() - t0, 2)

    def route(self, req: RouteRequest) -> dict:
        if req.mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        t0 = time.time()
        path = self.routers[req.mode].route(req)
        out = self.describers[req.mode].describe(path, req.profile)
        out = {"mode": req.mode, "mode_description": MODE_INFO[req.mode],
               "request": {"origin": list(req.origin), "destination": list(req.destination),
                           "profile": req.profile, "prefer": req.prefer,
                           "origin_level": req.origin_level, "destination_level": req.destination_level},
               **out}
        out["compute_ms"] = round((time.time() - t0) * 1000, 1)
        return out

    def try_route(self, req: RouteRequest) -> dict:
        try:
            return self.route(req)
        except NoRoute as exc:
            return {"mode": req.mode, "error": str(exc)}

    def data_quality(self) -> dict:
        rep = self.graphs["elevation_aware"].report
        planar = self.graphs["planar2d"].report
        return {
            "graph_stats": {m: g.stats() for m, g in self.graphs.items()},
            "build_seconds": self.build_seconds,
            "terrain_resolution_m": round(self.terrain.resolution_m, 2),
            "healed_ways": rep.get("healed_ways", []),
            "vertical_conflicts": rep.get("vertical_conflicts", []),
            "split_elevators": rep.get("split_elevators", []),
            "unattached_elevators": rep.get("unattached_elevators", []),
            "single_level_elevators": rep.get("single_level_elevators", []),
            "unused_step_counts": _unique(rep.get("unused_step_counts", []), "way"),
            "deck_components": rep.get("deck_components", []),
            "underpass_ways": len(rep.get("underpasses", [])),
            "summary": rep.get("summary", []),
            "planar2d_false_cross_level_links": len(planar.get("planar_cross_level_links", [])),
        }


def _unique(items: list[dict], key: str) -> list[dict]:
    seen, out = set(), []
    for it in items:
        if it[key] not in seen:
            seen.add(it[key])
            out.append(it)
    return out
