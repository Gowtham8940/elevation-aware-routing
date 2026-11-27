"""Elevation-aware graph preprocessing.

Pipeline (each step writes what it did into graph.report):

1. heal_levels      - infer missing bridge/layer tags from neighbouring ways
2. build_base       - OSM topology with the healed levels
3. split_conflicts  - disconnect ground ways glued to the middle of a deck
4. split_elevators  - one elevator node becomes one node per level + a
                      vertical edge; free-floating elevators are attached
5. solve_elevation  - deck elevations from abutments, stair heights, ele tags
                      and bridge heights; everything else from the DEM
6. mark_underpasses - split ground edges where a structure passes overhead

Nothing here is specific to the High Line or the Brooklyn Bridge. The only
structure-specific numbers come from OSM tags (layer, step_count, ele,
height) or from data/structure_controls.json, which plays the role of
surveyed `ele` values a mapper could add to OSM.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from pathlib import Path

import numpy as np

from . import geo
from .graph import LAYER_HEIGHT_M, Graph, Node, build_base, way_level
from .osm import OsmData
from .terrain import Terrain

STEP_RISE_M = 0.17          # typical riser height
DECK_SMOOTHING_M = 60.0     # how far a fixed control point "pulls" the prior
UNDER_HALF_WIDTH_M = 7.0    # half the width of the structure above an underpass
TUNNEL_DEPTH_M = 4.0        # per negative layer
WATER_FLOOR_M = 1.0         # lowest walkable surface (piers over water, NAVD88)
TRANSITION_KINDS = {"steps", "elevator", "ramp"}
# Vertical-conflict rule. "layer-gap" is the shipped rule; the others exist so
# scripts/validate.py can show the before/after of the fix (VALIDATION.md).
CONFLICT_RULE = os.environ.get("CONFLICT_RULE", "layer-gap")  # layer-gap | bridge-only | off


# ---------------------------------------------------------------- 1. healing
def heal_levels(osm: OsmData) -> tuple[dict[int, tuple[int, bool]], set[int], list[dict]]:
    """Infer missing bridge/layer tags from the ways around them.

    Works on chains, not single ways, because missing tags come in runs.
    Candidates are ways with no layer/bridge/tunnel key at all (an explicit
    layer=0 is the mapper saying "ground", and is trusted). Two rules:

    same-name  a connected run of untagged ways sharing a name is part of the
               deck if it attaches to elevated ways of that name at two or
               more distinct nodes (it is sandwiched inside the structure).
    enclosed   a connected run of unnamed untagged ways whose every junction
               with the rest of the network is an elevated way is part of the
               deck (a plaza or side path on the structure).

    Stairs and elevators are ignored as evidence either way: they exist
    precisely to connect levels. Iterated to a fixpoint.
    """
    levels = {w.id: way_level(w.tags) for w in osm.ways}
    by_id = {w.id: w for w in osm.ways}
    node_ways: dict[int, list] = defaultdict(list)
    for w in osm.ways:
        for n in w.nodes:
            node_ways[n].append(w)
    neutral = ("steps", "elevator")

    def candidate(w) -> bool:
        return (not levels[w.id][1] and w.highway not in neutral
                and not any(k in w.tags for k in ("layer", "bridge", "tunnel")))

    healed: set[int] = set()
    findings: list[dict] = []
    changed = True
    while changed:
        changed = False
        cands = {w.id for w in osm.ways if candidate(w) and w.id not in healed}
        seen: set[int] = set()
        for start in cands:
            if start in seen:
                continue
            name = by_id[start].tags.get("name")
            run, stack = [], [start]
            seen.add(start)
            while stack:  # connected run of candidates with the same name (or all unnamed)
                w = by_id[stack.pop()]
                run.append(w)
                for n in w.nodes:
                    for o in node_ways[n]:
                        if o.id in cands and o.id not in seen and o.tags.get("name") == name:
                            seen.add(o.id)
                            stack.append(o.id)
            run_ids = {w.id for w in run}
            deck_touch: dict[int, int] = {}
            ground_touch = 0
            for w in run:
                for n in w.nodes:
                    for o in node_ways[n]:
                        if o.id in run_ids or o.highway in neutral:
                            continue
                        if levels[o.id][1] and (name is None or o.tags.get("name") == name):
                            deck_touch[n] = levels[o.id][0]
                        elif not levels[o.id][1]:
                            ground_touch += 1
            rule = None
            if name and len(deck_touch) >= 2:
                rule = "same-name"
            elif name is None and len(deck_touch) >= 2 and ground_touch == 0:
                rule = "enclosed"
            if not rule:
                continue
            lvl = min(deck_touch.values())
            for w in run:
                levels[w.id] = (lvl, True)
                healed.add(w.id)
                n0 = osm.nodes[w.nodes[0]]
                findings.append({"way": w.id, "name": name, "rule": rule, "level": lvl,
                                 "run_size": len(run), "lat": n0.lat, "lon": n0.lon})
            changed = True
    return levels, healed, findings


# ------------------------------------------------------ 3. vertical conflicts
def split_conflicts(g: Graph) -> None:
    """A deck that continues through a node (two or more elevated edges) can't
    also be at grade there. If a plain ground way shares that node it is a
    mapping error or a missing tag, not a way down. Ways down are steps,
    elevators and ramps, or the end of a deck (one elevated edge = abutment).
    The ground side gets its own node, so routes can't drop off the deck."""
    for nid in list(g.nodes):
        if g.nodes[nid].kind == "elevator":
            continue
        inc = [g.edges[e] for e in g.adj[nid]]
        deck = [e for e in inc if e.elevated and e.kind != "steps"]
        ground = [e for e in inc if not e.elevated and e.kind == "walk" and e.level >= 0]
        if len(deck) < 2 or not ground:
            continue
        # A bridge tag (or a healed bridge) is a physical claim that the deck is
        # off the ground here. A bare layer=1 is only a drawing order, and such
        # ways do come down to grade, but a two-layer gap can't be bridged at a
        # single node either way.
        structural = [e for e in deck if e.healed or e.tags.get("bridge") not in (None, "no")]
        gap = max(e.level for e in deck) - min(e.level for e in ground)
        if CONFLICT_RULE == "off":
            continue
        if CONFLICT_RULE == "bridge-only" and len(structural) < 2:
            continue  # first version: missed layer=2 decks without a bridge tag
        if len(structural) < 2 and gap < 2:
            continue
        n = g.nodes[nid]
        copy = g.add_node(Node(g.new_node_id(), n.lat, n.lon, n.terrain, osm_id=n.osm_id,
                               kind="conflict-split"))
        for e in ground:
            g.rewire(e.id, nid, copy.id)
        g.report["vertical_conflicts"].append({
            "node": n.osm_id, "lat": n.lat, "lon": n.lon,
            "deck_ways": sorted({e.way_id for e in deck if e.way_id}),
            "deck_names": sorted({e.name for e in deck if e.name}),
            "ground_ways": sorted({e.way_id for e in ground if e.way_id}),
            "ground_names": sorted({e.name for e in ground if e.name}),
        })


# ---------------------------------------------------------- 4. elevators
def split_elevators(g: Graph, osm: OsmData) -> None:
    for nid in [n.id for n in g.nodes.values() if n.kind == "elevator"]:
        n = g.nodes[nid]
        by_level: dict[int, list[int]] = defaultdict(list)
        for eid in g.adj[nid]:
            by_level[g.edges[eid].level].append(eid)
        if len(by_level) < 2:
            g.report["single_level_elevators"].append({"node": n.osm_id, "lat": n.lat, "lon": n.lon,
                                                      "tags": osm.nodes[n.osm_id].tags})
            continue
        levels = sorted(by_level)
        ids = {levels[0]: nid}
        for lvl in levels[1:]:
            c = g.add_node(Node(g.new_node_id(), n.lat, n.lon, n.terrain, osm_id=n.osm_id, kind="elevator"))
            ids[lvl] = c.id
            for eid in by_level[lvl]:
                g.rewire(eid, nid, c.id)
        for lo, hi in zip(levels, levels[1:]):
            g.add_edge(ids[lo], ids[hi], length=1.0, way_id=None, tags={"highway": "elevator"},
                       level=hi, elevated=False, kind="elevator", name=osm.nodes[n.osm_id].tags.get("name"))
        g.report["split_elevators"].append({"node": n.osm_id, "levels": levels, "lat": n.lat, "lon": n.lon})

    # Elevators mapped as a lone node next to the structure, attached to nothing.
    in_graph = {n.osm_id for n in g.nodes.values()}
    deck_idx = g.spatial_index(lambda e: e.elevated and e.kind == "walk")
    ground_idx = g.spatial_index(lambda e: not e.elevated and e.kind == "walk" and e.level == 0)
    for on in osm.nodes.values():
        t = on.tags
        if t.get("highway") != "elevator" or on.id in in_graph:
            continue
        if "railway" in t or "-1" in str(t.get("level", "")) or t.get("access") == "private":
            continue
        top = _nearest_node(g, deck_idx, on.coord, 20.0)
        bottom = _nearest_node(g, ground_idx, on.coord, 30.0)
        if top is None or bottom is None:
            g.report["unattached_elevators"].append({"node": on.id, "lat": on.lat, "lon": on.lon,
                                                    "repaired": False})
            continue
        up = g.add_node(Node(g.new_node_id(), on.lat, on.lon, top.terrain, osm_id=on.id, kind="repair"))
        dn = g.add_node(Node(g.new_node_id(), on.lat, on.lon, bottom.terrain, osm_id=on.id, kind="repair"))
        deck_e = next(g.edges[x] for x in g.adj[top.id] if g.edges[x].elevated)
        g.add_edge(top.id, up.id, way_id=None, tags={"highway": "footway"}, level=deck_e.level,
                   elevated=True, kind="walk", name=deck_e.name, inferred=True)
        g.add_edge(dn.id, bottom.id, way_id=None, tags={"highway": "footway"}, level=0,
                   elevated=False, kind="walk", inferred=True)
        g.add_edge(dn.id, up.id, length=1.0, way_id=None, tags={"highway": "elevator"}, level=deck_e.level,
                   elevated=False, kind="elevator", inferred=True)
        g.report["unattached_elevators"].append({"node": on.id, "lat": on.lat, "lon": on.lon, "repaired": True,
                                                "deck": deck_e.name})


def _nearest_node(g: Graph, idx: geo.GridIndex, p, radius: float) -> Node | None:
    best, best_d = None, radius
    for e in idx.query(p[0], p[1], radius):
        for nid in (e.u, e.v):
            d = geo.dist(p, g.nodes[nid].coord)
            if d < best_d:
                best, best_d = g.nodes[nid], d
    return best


# ---------------------------------------------------------- 5. elevation
def _point_in_polygon(p, poly) -> bool:
    y, x = p
    inside = False
    for (y1, x1), (y2, x2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _solve(g: Graph, nodes: list[int], hard: dict[int, float], prior: dict[int, float],
           smoothing_m: float | None) -> dict[int, float]:
    """Minimise  sum_edges (e_i - e_j)^2 / len_ij  +  sum_i m_i (e_i - p_i)^2 / L^2
    with hard nodes fixed. L = None means pure harmonic interpolation between
    the hard nodes (linear along any chain). Solved exactly per component."""
    free = [n for n in nodes if n not in hard]
    if not free:
        return dict(hard)
    pos = {n: i for i, n in enumerate(free)}
    nset = set(nodes)
    A = np.zeros((len(free), len(free)))
    b = np.zeros(len(free))
    for n in free:
        i = pos[n]
        mass = 0.0
        for eid in g.adj[n]:
            e = g.edges[eid]
            m = e.other(n)
            if m not in nset:
                continue
            w = 1.0 / max(e.length, 1.0)
            mass += e.length / 2
            A[i, i] += w
            if m in pos:
                A[i, pos[m]] -= w
            else:
                b[i] += w * hard[m]
        if smoothing_m:
            s = max(mass, 1.0) / smoothing_m**2
            A[i, i] += s
            b[i] += s * prior[n]
        if A[i, i] == 0:
            A[i, i] = 1.0
            b[i] = prior.get(n, 0.0)
    try:
        x = np.linalg.solve(A, b)
    except np.linalg.LinAlgError:
        x = np.linalg.lstsq(A, b, rcond=None)[0]
    out = dict(hard)
    out.update({n: float(x[pos[n]]) for n in free})
    return out


def _components(g: Graph, members: set[int], edge_ok) -> list[list[int]]:
    seen: set[int] = set()
    comps = []
    for start in members:
        if start in seen:
            continue
        stack, comp = [start], []
        seen.add(start)
        while stack:
            n = stack.pop()
            comp.append(n)
            for eid in g.adj[n]:
                e = g.edges[eid]
                if not edge_ok(e):
                    continue
                m = e.other(n)
                if m in members and m not in seen:
                    seen.add(m)
                    stack.append(m)
        comps.append(comp)
    return comps


def _stair_heights(g: Graph, osm: OsmData, deck_nodes: set[int]) -> dict[int, tuple[float, list[int]]]:
    """Deck height from step_count: walk down from the deck through a chain of
    steps ways (flights separated by landings) until real ground. Usable only
    if every flight in the chain has a step_count; one counted flight on a
    three-flight staircase would otherwise pin the deck far too low."""
    by_end: dict[int, list] = defaultdict(list)
    for w in osm.ways:
        if w.highway == "steps":
            by_end[w.nodes[0]].append(w)
            by_end[w.nodes[-1]].append(w)

    def is_ground(nid: int) -> bool:
        return any(g.edges[e].kind == "walk" and not g.edges[e].elevated and g.edges[e].level >= 0
                   for e in g.adj.get(nid, ()))

    tops: dict[int, tuple[float, list[int]]] = {}
    for top in deck_nodes:
        for first in by_end.get(top, ()):
            steps, ways, node, way, ok = 0, [], top, first, True
            for _ in range(6):  # at most a few flights
                if "step_count" not in way.tags:
                    ok = False
                    break
                try:
                    steps += int(way.tags["step_count"])
                except ValueError:
                    ok = False
                    break
                ways.append(way.id)
                node = way.nodes[-1] if way.nodes[0] == node else way.nodes[0]
                if is_ground(node):
                    break
                nxt = [w for w in by_end.get(node, ()) if w.id not in ways]
                if len(nxt) != 1:
                    ok = False
                    break
                way = nxt[0]
            else:
                ok = False
            if ok and is_ground(node):
                tops[top] = (g.nodes[node].terrain + steps * STEP_RISE_M, ways)
            elif "step_count" in first.tags:
                g.report["unused_step_counts"].append(
                    {"way": first.id, "step_count": first.tags["step_count"],
                     "reason": "chain to ground has uncounted flights or branches"})
    return tops


def _label_structure(g: Graph, comp: list[int]) -> None:
    """A deck that spans water is a bridge; one over streets is an elevated
    path. The structure takes the most common way name on it (by length)."""
    cset = set(comp)
    edges = {eid for n in comp for eid in g.adj[n] if g.edges[eid].elevated
             and g.edges[eid].kind != "steps" and g.edges[eid].u in cset and g.edges[eid].v in cset}
    by_name: dict[str, float] = defaultdict(float)
    for eid in edges:
        e = g.edges[eid]
        if e.name:
            by_name[e.name] += e.length
    over_water = sum(g.edges[eid].length for eid in edges
                     if min(g.nodes[g.edges[eid].u].terrain, g.nodes[g.edges[eid].v].terrain) < 0.0)
    kind = "bridge" if over_water > 50 else "elevated"
    name = max(by_name, key=by_name.get) if by_name else None
    for eid in edges:
        g.edges[eid].structure = kind
        g.edges[eid].structure_name = name
    # transitions hanging off the deck inherit the name for cue wording
    for n in comp:
        for eid in g.adj[n]:
            e = g.edges[eid]
            if e.kind in TRANSITION_KINDS and e.structure_name is None:
                e.structure_name = name


def reclassify_steep_connectors(g: Graph) -> None:
    """An elevated walk way that reaches the ground in a few metres would be
    a 20-40 % slope. That is not a deck coming down to grade; it is stairs or
    a ramp mapped as a plain footway. Left alone it drags the deck down to
    the street in the elevation solve. Re-tag the chain as an (unverified)
    transition instead."""
    def deck_edges(n):
        return [g.edges[e] for e in g.adj[n] if g.edges[e].elevated and g.edges[e].kind == "walk"]

    for a in list(g.nodes):
        inc = [g.edges[e] for e in g.adj[a]]
        if not any(not e.elevated and e.kind == "walk" and e.level >= 0 for e in inc):
            continue
        de = deck_edges(a)
        if len(de) != 1:
            continue
        chain, length, prev, cur, e = [], 0.0, a, None, de[0]
        while True:
            chain.append(e)
            length += e.length
            cur = e.other(prev)
            nxt = [x for x in deck_edges(cur) if x.id != e.id]
            if len(nxt) != 1 or length > 60:
                break
            prev, e = cur, nxt[0]
        if length >= 15 and any(x.healed or x.tags.get("bridge") not in (None, "no") for x in chain):
            continue  # a real bridge span that slopes down to grade, not disguised stairs
        rise = LAYER_HEIGHT_M * min(max(x.level for x in chain), 2)
        if length > 60 or rise / max(length, 1.0) <= 0.15 or len(deck_edges(cur)) < 2:
            continue
        for x in chain:
            x.elevated = False
            x.kind = "ramp"
            x.inferred = True
        g.report["steep_connectors"].append({
            "ways": sorted({x.way_id for x in chain if x.way_id}), "length_m": round(length, 1),
            "assumed_rise_m": rise, "lat": g.nodes[a].lat, "lon": g.nodes[a].lon,
            "note": "elevated footway reaching the ground too steeply: treated as unverified stairs/ramp"})


def solve_elevation(g: Graph, osm: OsmData, controls_file: Path | None) -> None:
    reclassify_steep_connectors(g)
    deck_nodes = {n for n in g.nodes if g.is_deck(n)}
    clamped = 0

    # Ground and tunnel nodes first: bare-earth DEM is right for them.
    for n in g.nodes.values():
        if n.id in deck_nodes:
            continue
        inc = [g.edges[e] for e in g.adj[n.id]]
        if inc and all(e.kind in TRANSITION_KINDS for e in inc):
            n.ele = None  # interior of stairs/ramps: interpolated later
        elif inc and all(e.level < 0 for e in inc):
            n.ele = n.terrain + TUNNEL_DEPTH_M * min(e.level for e in inc)
        elif n.terrain < WATER_FLOOR_M:
            # Bare-earth DEM over water is bathymetry. Anyone walking here is on
            # a pier or esplanade, so the walking surface is at least this high.
            n.ele = WATER_FLOOR_M
            clamped += 1
        else:
            n.ele = n.terrain

    g.report["summary"].append({"ground_nodes_clamped_over_water": clamped})
    controls = json.loads(controls_file.read_text())["controls"] if controls_file and controls_file.exists() else []
    bridge_polys = []
    for bw in osm.bridges:
        h = bw.tags.get("height")
        try:
            h = float(str(h).split()[0]) if h else None
        except ValueError:
            h = None
        poly = [osm.nodes[n].coord for n in bw.nodes if n in osm.nodes]
        if h and len(poly) >= 3:
            bridge_polys.append((bw, poly, h))

    step_tops = _stair_heights(g, osm, deck_nodes)

    for comp in _components(g, deck_nodes, lambda e: e.elevated and e.kind != "steps"):
        hard: dict[int, float] = {}
        prior: dict[int, float] = {}
        sources = defaultdict(int)
        strong = False
        for nid in comp:
            n = g.nodes[nid]
            inc = [g.edges[e] for e in g.adj[nid]]
            lvl = max(e.level for e in inc if e.elevated and e.kind != "steps")
            prior[nid] = max(n.terrain, 0.0) + LAYER_HEIGHT_M * lvl
            if any(not e.elevated and e.kind == "walk" and e.level >= 0 for e in inc):
                hard[nid] = max(n.terrain, WATER_FLOOR_M)  # abutment: deck meets the street at grade
                sources["abutment"] += 1
            if n.osm_id in osm.nodes and "ele" in osm.nodes[n.osm_id].tags:
                try:
                    hard[nid] = float(osm.nodes[n.osm_id].tags["ele"])
                    sources["osm_ele"] += 1
                    strong = True
                except ValueError:
                    pass
            if nid in step_tops:
                hard[nid] = step_tops[nid][0]
                sources["step_count"] += 1

        for bw, poly, h in bridge_polys:
            inside = [nid for nid in comp if _point_in_polygon(g.nodes[nid].coord, poly)]
            if len(inside) < 5 or min(g.nodes[n].terrain for n in inside) > 1.0:
                continue  # only for structures spanning water, where the DEM is useless
            # Pin the height at the middle of the water crossing (the main span),
            # not the outline's centroid: approaches are rarely symmetric.
            wet = [n for n in inside if g.nodes[n].terrain < 0.0] or inside
            cy = sum(g.nodes[n].lat for n in wet) / len(wet)
            cx = sum(g.nodes[n].lon for n in wet) / len(wet)
            mid = min(wet, key=lambda n: geo.dist(g.nodes[n].coord, (cy, cx)))
            hard[mid] = h
            sources[f"bridge_height:{bw.tags.get('name', bw.id)}"] += 1
            strong = True

        for c in controls:
            near = min(comp, key=lambda n: geo.dist(g.nodes[n].coord, (c["lat"], c["lon"])))
            if geo.dist(g.nodes[near].coord, (c["lat"], c["lon"])) <= c.get("radius_m", 15):
                hard[near] = c["ele"]
                sources["curated"] += 1
                strong = True

        result = _solve(g, comp, hard, prior, None if strong else DECK_SMOOTHING_M)
        for nid, ele in result.items():
            g.nodes[nid].ele = ele
        names = sorted({g.edges[e].name for n in comp for e in g.adj[n]
                        if g.edges[e].elevated and g.edges[e].name})
        _label_structure(g, comp)
        if len(comp) >= 10:
            eles = [g.nodes[n].ele for n in comp]
            g.report["deck_components"].append({
                "names": names[:6], "nodes": len(comp), "controls": dict(sources),
                "ele_min": round(min(eles), 1), "ele_max": round(max(eles), 1),
                "mode": "pinned" if strong else f"screened({DECK_SMOOTHING_M:.0f} m)",
            })

    # Fill stair / ramp interiors between known neighbours.
    unknown = {n.id for n in g.nodes.values() if n.ele is None}
    for comp in _components(g, unknown, lambda e: True):
        cset = set(comp)
        boundary = {}
        for nid in comp:
            for eid in g.adj[nid]:
                m = g.edges[eid].other(nid)
                if m not in cset and g.nodes[m].ele is not None:
                    boundary[m] = g.nodes[m].ele
        if not boundary:
            for nid in comp:
                g.nodes[nid].ele = g.nodes[nid].terrain
            continue
        res = _solve(g, comp + list(boundary), boundary, {}, None)
        for nid in comp:
            g.nodes[nid].ele = res[nid]


# ---------------------------------------------------------- 6. underpasses
def mark_underpasses(g: Graph, osm: OsmData, terrain: Terrain) -> None:
    overhead = []
    for e in g.edges.values():
        if e.elevated and e.kind == "walk":
            overhead.append((g.nodes[e.u].coord, g.nodes[e.v].coord,
                             e.structure_name or e.name or "an elevated walkway"))
    for w in osm.overhead:
        coords = [osm.nodes[n].coord for n in w.nodes if n in osm.nodes]
        for a, b in zip(coords, coords[1:]):
            overhead.append((a, b, w.tags.get("name") or "a bridge"))
    idx = geo.GridIndex()
    for item in overhead:
        idx.insert(item, item[0], item[1])

    for e in list(g.edges.values()):
        if e.elevated or e.kind != "walk" or e.level < 0:
            continue
        a, b = g.nodes[e.u].coord, g.nodes[e.v].coord
        hits = []
        for c, d, name in idx.query_segment(a, b):
            x = geo.segment_intersection(a, b, c, d)
            if x:
                hits.append((x[0], name))
        if not hits:
            continue
        half = UNDER_HALF_WIDTH_M / e.length
        intervals = sorted((max(0.0, t - half), min(1.0, t + half), name) for t, name in hits)
        merged = []
        for lo, hi, name in intervals:
            if merged and lo <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi, name])
        cuts, labels = [], []
        prev = 0.0
        for lo, hi, name in merged:
            if lo > prev + 1e-6:
                cuts.append(lo); labels.append(None)
            if hi < 1 - 1e-6:
                cuts.append(hi)
            labels.append(name)
            prev = hi
        if prev < 1 - 1e-6:
            labels.append(None)
        new_ids = g.split_edge_at(e.id, cuts, "under-split", terrain)
        for eid, label in zip(new_ids, labels):
            g.edges[eid].under = label
        g.report["underpasses"].append({"way": e.way_id, "name": e.name,
                                        "under": sorted({m[2] for m in merged})})


# ---------------------------------------------------------- pipeline
def build_aware(osm: OsmData, terrain: Terrain, controls_file: Path | None) -> Graph:
    levels, healed, findings = heal_levels(osm)
    g = build_base(osm, terrain, "elevation_aware", level_override=levels, healed=healed)
    g.report["healed_ways"] = findings
    split_elevators(g, osm)   # before conflicts: an elevator node legitimately joins levels
    split_conflicts(g)
    solve_elevation(g, osm, controls_file)
    mark_underpasses(g, osm, terrain)
    return g
