"""Load Overpass JSON and decide what a pedestrian may walk on.

The access rules are a simplified version of the foot profiles in
OpenRouteService / GraphHopper, so the baseline behaves like those engines.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

ALWAYS_WALKABLE = {
    "footway", "path", "pedestrian", "steps", "living_street", "residential",
    "unclassified", "tertiary", "tertiary_link", "secondary", "secondary_link",
    "primary", "primary_link", "service", "track", "elevator", "corridor",
}
WALKABLE_IF_FOOT_YES = {"trunk", "trunk_link", "motorway", "motorway_link", "cycleway"}
FOOT_YES = {"yes", "designated", "permissive", "official"}
FOOT_NO = {"no", "private", "use_sidepath"}


@dataclass
class OsmNode:
    id: int
    lat: float
    lon: float
    tags: dict = field(default_factory=dict)

    @property
    def coord(self) -> tuple[float, float]:
        return (self.lat, self.lon)


@dataclass
class OsmWay:
    id: int
    nodes: list[int]
    tags: dict

    @property
    def highway(self) -> str | None:
        return self.tags.get("highway")


@dataclass
class OsmData:
    nodes: dict[int, OsmNode]
    ways: list[OsmWay]          # walkable highway ways only
    bridges: list[OsmWay]       # man_made=bridge outlines
    overhead: list[OsmWay]      # non-walkable bridge ways (roadways), for underpass detection
    regions: list[str]


def is_walkable(tags: dict) -> bool:
    hw = tags.get("highway")
    if hw is None:
        return False
    foot = tags.get("foot")
    if foot in FOOT_NO:
        return False
    if tags.get("access") in {"no", "private"} and foot not in FOOT_YES:
        return False
    if hw in ALWAYS_WALKABLE:
        return True
    if hw in WALKABLE_IF_FOOT_YES:
        if hw == "cycleway":
            return foot in FOOT_YES or foot is None and tags.get("segregated") is not None
        return foot in FOOT_YES
    return False


def load(raw_dir: Path, regions: list[str]) -> OsmData:
    nodes: dict[int, OsmNode] = {}
    ways: list[OsmWay] = []
    bridges: list[OsmWay] = []
    overhead: list[OsmWay] = []
    seen_ways: set[int] = set()
    for region in regions:
        data = json.loads((raw_dir / region / "osm.json").read_text())
        for el in data["elements"]:
            if el["type"] == "node":
                nodes[el["id"]] = OsmNode(el["id"], el["lat"], el["lon"], el.get("tags", {}))
        for el in data["elements"]:
            if el["type"] != "way" or el["id"] in seen_ways:
                continue
            seen_ways.add(el["id"])
            way = OsmWay(el["id"], el["nodes"], el.get("tags", {}))
            if way.tags.get("man_made") == "bridge":
                bridges.append(way)
            elif is_walkable(way.tags):
                ways.append(way)
            elif way.tags.get("bridge") not in (None, "no") and "highway" in way.tags:
                overhead.append(way)
    # Drop node references outside the extract (ways clipped by the bbox).
    for way in ways:
        way.nodes = [n for n in way.nodes if n in nodes]
    ways = [w for w in ways if len(w.nodes) >= 2]
    return OsmData(nodes, ways, bridges, overhead, regions)
