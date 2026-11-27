"""Snapping and shortest paths over a Graph.

The router is deliberately small: Dijkstra/A* over the preprocessed graph with
a per-query overlay for the snapped origin/destination. The engineering lives
in the graph (structures.py) and in the cost function below. Swapping this for
ORS/GraphHopper means exporting the same graph and porting `edge_cost` to a
custom weighting; see ARCHITECTURE.md.
"""
from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field

from . import geo
from .graph import Edge, Graph, Node

WALK_SPEED = 1.33          # m/s on the flat (4.8 km/h)
STAIR_SPEED = 0.55         # m/s horizontal along a flight
STAIR_UP_S_PER_M = 2.5     # extra seconds per metre climbed on stairs
STAIR_DOWN_S_PER_M = 1.2
ELEVATOR_WAIT_S = 45.0
ELEVATOR_S_PER_M = 1.0
CROSSING_WAIT_S = 6.0
SNAP_RADIUS_M = 80.0
GPS_SIGMA_M = 5.0          # phone GPS error in a dense city, 1 sigma (optimistic)
DECK_PRIOR = 0.3           # share of walkers near a structure who are on it (tuned, see VALIDATION.md)
PREFER_FACTORS = {          # multiplier on deck edges
    "none": 1.0,
    "elevated": 0.6,       # experience routing: the High Line is the point
    "ground": 1.8,
}
ORIGIN, DEST = -10_000_001, -10_000_002


@dataclass
class RouteRequest:
    origin: tuple[float, float]
    destination: tuple[float, float]
    mode: str = "elevation_aware"        # standard | planar2d | elevation_aware
    profile: str = "walk"                # walk | step_free
    prefer: str = "none"                 # none | elevated | ground
    origin_level: str = "auto"           # auto | ground | elevated
    destination_level: str = "auto"


@dataclass
class Snap:
    edge: Edge
    t: float
    dist: float
    point: tuple[float, float]


@dataclass
class Path:
    steps: list[tuple[Edge, int, int]]   # (edge, from node, to node)
    nodes: dict[int, Node]
    cost: float
    snaps: tuple[Snap, Snap]
    warnings: list[str] = field(default_factory=list)


class NoRoute(Exception):
    pass


class Router:
    def __init__(self, g: Graph, aware: bool):
        self.g = g
        self.aware = aware
        self.idx = g.spatial_index(lambda e: e.kind in ("walk", "ramp", "steps"))

    # ------------------------------------------------------------ snapping
    def candidates(self, p):
        out = []
        for e in self.idx.query(p[0], p[1], SNAP_RADIUS_M):
            a, b = self.g.nodes[e.u].coord, self.g.nodes[e.v].coord
            t, d = geo.project_point(p, a, b)
            if d <= SNAP_RADIUS_M:
                out.append(Snap(e, t, d, geo.lerp(a, b, t)))
        out.sort(key=lambda s: (s.dist, s.edge.kind != "walk"))
        return out

    def snap(self, p, level: str, label: str, warnings: list[str]) -> Snap:
        cands = self.candidates(p)
        if not cands:
            raise NoRoute(f"{label} is more than {SNAP_RADIUS_M:.0f} m from any walkable way")
        if not self.aware:
            return cands[0]  # nearest edge, whatever level it is on
        cands = [c for c in cands if c.edge.kind != "steps"] or cands
        deck = [c for c in cands if c.edge.elevated]
        ground = [c for c in cands if not c.edge.elevated and c.edge.level >= 0]
        if level == "elevated":
            if deck:
                return deck[0]
            warnings.append(f"{label}: no elevated walkway within {SNAP_RADIUS_M:.0f} m, used nearest way")
            return cands[0]
        if level == "ground":
            if ground:
                return ground[0]
            warnings.append(f"{label}: no street-level way within {SNAP_RADIUS_M:.0f} m, used nearest way")
            return cands[0]
        best = cands[0]
        if best.edge.elevated and ground and self.prefer_ground(ground[0].dist, best.dist):
            name = best.edge.structure_name or "an elevated walkway"
            warnings.append(
                f"{label} is where {name} overlaps the street grid; assumed street level. "
                f"Pass {label}_level=elevated if the walker is on {name}.")
            return ground[0]
        if not best.edge.elevated and deck and deck[0].dist <= best.dist + 3.0:
            name = deck[0].edge.structure_name or "an elevated walkway"
            warnings.append(f"{label} is directly under or beside {name}; assumed street level.")
        return best

    @staticmethod
    def prefer_ground(d_ground: float, d_deck: float) -> bool:
        """Which level is a GPS fix on, when a deck and a street overlap?
        Compare likelihoods under Gaussian GPS error, weighted by a prior that
        most pedestrians near a structure are on the street below it:
            P(ground) * exp(-dg^2 / 2s^2)  >  P(deck) * exp(-dd^2 / 2s^2)
        With s = 5 m and P(deck) = 0.3 a fix right on the deck line is taken
        as street level if a street is within ~6.5 m."""
        s2 = 2 * GPS_SIGMA_M ** 2
        lhs = math.log(1 - DECK_PRIOR) - d_ground ** 2 / s2
        rhs = math.log(DECK_PRIOR) - d_deck ** 2 / s2
        return lhs > rhs

    # ------------------------------------------------------------ costs
    def edge_cost(self, e: Edge, a: Node, b: Node, req: RouteRequest) -> float:
        """Seconds to traverse e from a to b, scaled by preferences."""
        if not self.aware:
            if req.profile == "step_free" and e.kind == "steps":
                return math.inf
            return e.length / WALK_SPEED
        dz = (b.ele or 0.0) - (a.ele or 0.0)
        if e.kind == "elevator":
            return ELEVATOR_WAIT_S + abs(dz) * ELEVATOR_S_PER_M
        if e.kind == "steps":
            if req.profile == "step_free":
                return math.inf
            return e.length / STAIR_SPEED + (dz * STAIR_UP_S_PER_M if dz > 0 else -dz * STAIR_DOWN_S_PER_M)
        grade = dz / e.length if e.length > 0 else 0.0
        if not e.elevated and e.length < 15:
            grade = 0.0  # DEM noise over very short ground edges
        grade = max(-0.25, min(0.25, grade))
        speed = 6.0 * math.exp(-3.5 * abs(grade + 0.05)) / 3.6 * (WALK_SPEED / 1.4)  # Tobler, normalised
        t = e.length / speed
        if req.profile == "step_free" and abs(grade) > 0.0833:
            t *= 4.0  # steeper than the ADA ramp limit
        if e.tags.get("footway") == "crossing":
            t += CROSSING_WAIT_S
        if e.elevated:
            t *= PREFER_FACTORS.get(req.prefer, 1.0)
        return t

    def travel_time(self, e: Edge, a: Node, b: Node, profile: str) -> float:
        """Unweighted time, for reporting."""
        return self.edge_cost(e, a, b, RouteRequest(a.coord, b.coord, profile=profile, prefer="none"))

    # ------------------------------------------------------------ search
    def route(self, req: RouteRequest) -> Path:
        warnings: list[str] = []
        so = self.snap(req.origin, req.origin_level, "origin", warnings)
        sd = self.snap(req.destination, req.destination_level, "destination", warnings)
        nodes: dict[int, Node] = {}
        extra: dict[int, list[Edge]] = {}

        def vnode(nid: int, s: Snap) -> Node:
            a, b = self.g.nodes[s.edge.u], self.g.nodes[s.edge.v]
            ele = (a.ele or 0) + ((b.ele or 0) - (a.ele or 0)) * s.t
            terr = a.terrain + (b.terrain - a.terrain) * s.t
            n = Node(nid, s.point[0], s.point[1], terr, ele, kind="virtual")
            nodes[nid] = n
            return n

        def vedge(u: int, v: int, s: Snap, frac: float) -> Edge:
            e = Edge(-1, u, v, max(s.edge.length * frac, 0.01), **self.g.clone_attrs(s.edge))
            extra.setdefault(u, []).append(e)
            extra.setdefault(v, []).append(e)
            return e

        vnode(ORIGIN, so)
        vnode(DEST, sd)
        vedge(ORIGIN, so.edge.u, so, so.t)
        vedge(ORIGIN, so.edge.v, so, 1 - so.t)
        vedge(DEST, sd.edge.u, sd, sd.t)
        vedge(DEST, sd.edge.v, sd, 1 - sd.t)
        if so.edge.id == sd.edge.id:
            vedge(ORIGIN, DEST, so, abs(so.t - sd.t))

        def node(nid: int) -> Node:
            return nodes.get(nid) or self.g.nodes[nid]

        dest = node(DEST)
        vmax = WALK_SPEED * 1.25 / min(PREFER_FACTORS.get(req.prefer, 1.0), 1.0) if self.aware else WALK_SPEED

        def h(n: Node) -> float:
            return geo.dist(n.coord, dest.coord) / vmax

        dist = {ORIGIN: 0.0}
        prev: dict[int, tuple[int, Edge]] = {}
        heap = [(h(node(ORIGIN)), 0.0, ORIGIN)]
        done = set()
        while heap:
            _, d, n = heapq.heappop(heap)
            if n in done:
                continue
            done.add(n)
            if n == DEST:
                break
            a = node(n)
            for e in [self.g.edges[x] for x in self.g.adj.get(n, ())] + extra.get(n, []):
                m = e.other(n)
                if m in done:
                    continue
                if m in (ORIGIN, DEST) and e.id >= 0:
                    continue
                b = node(m)
                c = self.edge_cost(e, a, b, req)
                if math.isinf(c):
                    continue
                nd = d + c
                if nd < dist.get(m, math.inf):
                    dist[m] = nd
                    prev[m] = (n, e)
                    heapq.heappush(heap, (nd + h(b), nd, m))
        if DEST not in done:
            raise NoRoute("no walkable connection between origin and destination"
                          + (" without stairs" if req.profile == "step_free" else ""))
        steps = []
        n = DEST
        while n != ORIGIN:
            p, e = prev[n]
            steps.append((e, p, n))
            n = p
        steps.reverse()
        used = {**{nid: node(nid) for _, a, b in steps for nid in (a, b)}}
        return Path(steps, used, dist[DEST], (so, sd), warnings)
