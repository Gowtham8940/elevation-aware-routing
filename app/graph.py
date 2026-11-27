"""Pedestrian graph shared by all three routing modes.

Every edge is a straight segment between two graph nodes, built from
consecutive nodes of an OSM way. Graph nodes start as OSM nodes; the
elevation-aware pipeline later splits some of them (elevators, conflicting
junctions) and adds others (underpass split points), so graph ids and OSM ids
are tracked separately.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from . import geo
from .osm import OsmData, OsmWay
from .terrain import Terrain

LAYER_HEIGHT_M = 4.5  # fallback clearance per OSM layer when nothing better is known


@dataclass
class Node:
    id: int
    lat: float
    lon: float
    terrain: float = 0.0
    ele: float | None = None
    osm_id: int | None = None
    kind: str = ""  # "", "elevator", "crossing-split", "under-split", "repair"

    @property
    def coord(self) -> tuple[float, float]:
        return (self.lat, self.lon)


@dataclass
class Edge:
    id: int
    u: int
    v: int
    length: float
    way_id: int | None
    tags: dict
    level: int
    elevated: bool
    kind: str  # walk | steps | elevator | ramp
    name: str | None = None
    under: str | None = None     # structure passing overhead (underpass detection)
    inferred: bool = False       # created by data repair, not present in OSM
    healed: bool = False         # level inferred from neighbours, not from tags
    structure: str | None = None       # "bridge" | "elevated" for deck edges
    structure_name: str | None = None  # e.g. "High Line"

    def other(self, n: int) -> int:
        return self.v if n == self.u else self.u


def parse_layer(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return max(int(float(v)) for v in str(value).split(";"))
    except ValueError:
        return None


def way_level(tags: dict) -> tuple[int, bool]:
    """(vertical layer, is_elevated) from raw tags.

    OSM `layer` is a relative stacking order, not a height. A bridge without a
    layer is layer 1 by convention; a tunnel without one is -1.
    """
    layer = parse_layer(tags.get("layer"))
    bridge = tags.get("bridge") not in (None, "no")
    tunnel = tags.get("tunnel") not in (None, "no")
    if layer is None:
        layer = 1 if bridge else -1 if tunnel else 0
    elevated = bridge or layer >= 1
    if elevated:
        layer = max(layer, 1)
    return layer, elevated


def edge_kind(tags: dict) -> str:
    hw = tags.get("highway")
    if hw == "steps":
        return "steps"
    if hw == "elevator":
        return "elevator"
    if "incline" in tags or tags.get("footway") == "ramp" or tags.get("ramp") == "yes":
        return "ramp"
    return "walk"


class Graph:
    def __init__(self, name: str):
        self.name = name
        self.nodes: dict[int, Node] = {}
        self.edges: dict[int, Edge] = {}
        self.adj: dict[int, list[int]] = defaultdict(list)
        self._next_node = -1
        self._next_edge = 0
        self.report: dict[str, list] = defaultdict(list)  # data-quality findings

    # ---- construction -------------------------------------------------
    def new_node_id(self) -> int:
        self._next_node -= 1
        return self._next_node

    def add_node(self, node: Node) -> Node:
        self.nodes[node.id] = node
        return node

    def add_edge(self, u: int, v: int, **attrs) -> Edge:
        length = attrs.pop("length", None)
        if length is None:
            length = geo.dist(self.nodes[u].coord, self.nodes[v].coord)
        e = Edge(self._next_edge, u, v, max(length, 0.01), **attrs)
        self._next_edge += 1
        self.edges[e.id] = e
        self.adj[u].append(e.id)
        self.adj[v].append(e.id)
        return e

    def remove_edge(self, eid: int) -> Edge:
        e = self.edges.pop(eid)
        self.adj[e.u].remove(eid)
        self.adj[e.v].remove(eid)
        return e

    def rewire(self, eid: int, old: int, new: int) -> None:
        e = self.edges[eid]
        self.adj[old].remove(eid)
        self.adj[new].append(eid)
        if e.u == old:
            e.u = new
        else:
            e.v = new

    def clone_attrs(self, e: Edge) -> dict:
        return dict(way_id=e.way_id, tags=e.tags, level=e.level, elevated=e.elevated,
                    kind=e.kind, name=e.name, under=e.under, inferred=e.inferred,
                    healed=e.healed, structure=e.structure, structure_name=e.structure_name)

    def split_edge_at(self, eid: int, ts: list[float], kind: str, terrain: Terrain | None,
                      shared: list[int] | None = None) -> list[int]:
        """Split edge at fractions ts (sorted, measured from e.u). Returns the
        new edge ids in order u -> v. `shared` lets a caller reuse node ids."""
        e = self.remove_edge(eid)
        a, b = self.nodes[e.u], self.nodes[e.v]
        chain = [e.u]
        for i, t in enumerate(ts):
            if shared is not None:
                nid = shared[i]
                if nid not in self.nodes:
                    lat, lon = geo.lerp(a.coord, b.coord, t)
                    self.add_node(Node(nid, lat, lon, terrain.sample(lat, lon) if terrain else 0.0,
                                       kind=kind))
            else:
                lat, lon = geo.lerp(a.coord, b.coord, t)
                nid = self.new_node_id()
                ele = None
                if a.ele is not None and b.ele is not None:
                    ele = a.ele + (b.ele - a.ele) * t
                self.add_node(Node(nid, lat, lon, terrain.sample(lat, lon) if terrain else 0.0,
                                   ele=ele, kind=kind))
            chain.append(nid)
        chain.append(e.v)
        out = []
        for x, y in zip(chain, chain[1:]):
            out.append(self.add_edge(x, y, **self.clone_attrs(e)).id)
        return out

    # ---- queries ------------------------------------------------------
    def spatial_index(self, predicate=None) -> geo.GridIndex:
        idx = geo.GridIndex()
        for e in self.edges.values():
            if predicate is None or predicate(e):
                idx.insert(e, self.nodes[e.u].coord, self.nodes[e.v].coord)
        return idx

    def is_deck(self, nid: int) -> bool:
        """On a deck surface. Elevated stairs don't count: a staircase is a
        vertical discontinuity between levels, not part of either surface."""
        return any(self.edges[eid].elevated and self.edges[eid].kind != "steps" for eid in self.adj[nid])

    def stats(self) -> dict:
        return {
            "nodes": len(self.nodes),
            "edges": len(self.edges),
            "elevated_edges": sum(1 for e in self.edges.values() if e.elevated),
            "steps_edges": sum(1 for e in self.edges.values() if e.kind == "steps"),
            "elevator_edges": sum(1 for e in self.edges.values() if e.kind == "elevator"),
        }


def build_base(osm: OsmData, terrain: Terrain, name: str,
               level_override: dict[int, tuple[int, bool]] | None = None,
               healed: set[int] | None = None) -> Graph:
    """OSM topology as-is: ways connect only through shared nodes. This is how
    ORS/GraphHopper/OSRM build their graphs, so it is the `standard` baseline."""
    g = Graph(name)
    level_override = level_override or {}
    healed = healed or set()
    for way in osm.ways:
        for nid in way.nodes:
            if nid not in g.nodes:
                n = osm.nodes[nid]
                g.add_node(Node(nid, n.lat, n.lon, terrain.sample(n.lat, n.lon), osm_id=nid,
                                kind="elevator" if n.tags.get("highway") == "elevator" else ""))
    for way in osm.ways:
        level, elevated = level_override.get(way.id) or way_level(way.tags)
        kind = edge_kind(way.tags)
        for a, b in zip(way.nodes, way.nodes[1:]):
            if a == b:
                continue
            g.add_edge(a, b, way_id=way.id, tags=way.tags, level=level, elevated=elevated,
                       kind=kind, name=way.tags.get("name"), healed=way.id in healed)
    return g


def set_terrain_elevation(g: Graph) -> None:
    for n in g.nodes.values():
        n.ele = n.terrain


def planarize(g: Graph, terrain: Terrain) -> int:
    """Insert a shared node wherever two edges cross geometrically, ignoring
    layers. This reproduces how a network built from 2D line geometry (GIS
    centrelines, naive map matching, "nearest line" snapping) behaves: an
    elevated walkway becomes connected to every street it passes over."""
    idx = g.spatial_index()
    crossings: dict[int, list[tuple[float, int]]] = defaultdict(list)
    done: set[tuple[int, int]] = set()
    for e in list(g.edges.values()):
        a, b = g.nodes[e.u].coord, g.nodes[e.v].coord
        for f in idx.query_segment(a, b):
            if f.id == e.id or f.way_id == e.way_id:
                continue
            key = (min(e.id, f.id), max(e.id, f.id))
            if key in done:
                continue
            done.add(key)
            if {e.u, e.v} & {f.u, f.v}:
                continue
            hit = geo.segment_intersection(a, b, g.nodes[f.u].coord, g.nodes[f.v].coord)
            if hit is None:
                continue
            t, u = hit
            nid = g.new_node_id()
            crossings[e.id].append((t, nid))
            crossings[f.id].append((u, nid))
            if e.level != f.level:
                g.report["planar_cross_level_links"].append(
                    {"node": nid, "ways": [e.way_id, f.way_id],
                     "names": [e.name, f.name], "levels": [e.level, f.level]})
    for eid, cuts in crossings.items():
        cuts.sort()
        g.split_edge_at(eid, [t for t, _ in cuts], "crossing-split", terrain,
                        shared=[nid for _, nid in cuts])
    return sum(len(c) for c in crossings.values()) // 2


def way_index(osm: OsmData) -> dict[int, OsmWay]:
    return {w.id: w for w in osm.ways}
