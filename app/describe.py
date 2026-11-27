"""Turn a Path into what the client needs: classified segments, an elevation
profile and spoken navigation cues.

Cues are generated from the segment sequence, not from hand-written routes:
every rule keys on a transition (street -> stairs -> elevated, a crest on a
bridge, a structure overhead) so the same code describes any route.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import geo
from .graph import Edge, Graph
from .router import Path, Router
from .terrain import Terrain

PROFILE_STEP_M = 10.0
ROAD_HIGHWAYS = {"residential", "primary", "secondary", "tertiary", "unclassified",
                 "living_street", "pedestrian", "primary_link", "secondary_link",
                 "tertiary_link", "service", "trunk"}
PATH_HIGHWAYS = {"footway", "path", "pedestrian", "cycleway", "track", "corridor"}
TRANSITIONS = {"stairs", "elevator", "ramp"}
LEVEL_CLASSES = {"elevated-path", "bridge"}


# ------------------------------------------------------------ classification
def classify(e: Edge, aware: bool) -> str:
    if not aware:
        # What a stock engine can tell you from way tags (ORS "waytype").
        if e.kind == "steps":
            return "stairs"
        if e.tags.get("highway") in PATH_HIGHWAYS:
            return "path"
        return "street"
    if e.kind == "elevator":
        return "elevator"
    if e.kind == "steps":
        return "stairs"
    if e.elevated:
        return "bridge" if e.structure == "bridge" else "elevated-path"
    if e.level < 0 or e.tags.get("tunnel") not in (None, "no") or e.tags.get("covered") == "yes" or e.under:
        return "underpass"
    if e.kind == "ramp":
        return "ramp"
    if e.tags.get("footway") == "crossing" or e.tags.get("highway") == "crossing":
        return "crossing"
    if e.tags.get("highway") in PATH_HIGHWAYS and e.tags.get("footway") != "sidewalk":
        return "path"
    return "street"


@dataclass
class Segment:
    cls: str
    name: str | None
    structure_name: str | None
    under: str | None
    coords: list[tuple[float, float]] = field(default_factory=list)
    eles: list[float] = field(default_factory=list)
    terrains: list[float] = field(default_factory=list)
    start_m: float = 0.0
    length: float = 0.0
    time_s: float = 0.0
    edges: list[Edge] = field(default_factory=list)

    @property
    def climb(self) -> float:
        return self.eles[-1] - self.eles[0]

    def bearing_in(self) -> float:
        return geo.bearing(self.coords[0], self.coords[min(len(self.coords) - 1, _ahead(self.coords, 0, 12))])

    def bearing_out(self) -> float:
        n = len(self.coords) - 1
        return geo.bearing(self.coords[_behind(self.coords, n, 12)], self.coords[n])


def _ahead(coords, i, metres):
    d = 0.0
    for j in range(i + 1, len(coords)):
        d += geo.dist(coords[j - 1], coords[j])
        if d >= metres:
            return j
    return len(coords) - 1


def _behind(coords, i, metres):
    d = 0.0
    for j in range(i - 1, -1, -1):
        d += geo.dist(coords[j + 1], coords[j])
        if d >= metres:
            return j
    return 0


# ------------------------------------------------------------ main entry
class Describer:
    def __init__(self, g: Graph, router: Router, terrain: Terrain, aware: bool):
        self.g = g
        self.router = router
        self.terrain = terrain
        self.aware = aware
        named = [e for e in g.edges.values()
                 if e.name and not e.elevated and e.level >= 0 and e.tags.get("highway") in ROAD_HIGHWAYS]
        self.street_idx = geo.GridIndex()
        for e in named:
            self.street_idx.insert(e, g.nodes[e.u].coord, g.nodes[e.v].coord)

    def street_near(self, p, radius=70.0, exclude: set[str] | None = None) -> str | None:
        best, best_d = None, radius
        for e in self.street_idx.query(p[0], p[1], radius):
            if exclude and e.name in exclude:
                continue
            _, d = geo.project_point(p, self.g.nodes[e.u].coord, self.g.nodes[e.v].coord)
            if d < best_d:
                best, best_d = e.name, d
        return best

    def describe(self, path: Path, profile: str) -> dict:
        segs = self.segments(path, profile)
        prof = self.profile(segs)
        cues = self.cues(segs) if self.aware else self.basic_cues(segs)
        return {
            "summary": self.summary(segs, prof, path),
            "route": self.geojson(segs, cues),
            "segments": [self.seg_json(s) for s in segs],
            "elevation_profile": prof,
            "cues": cues,
            "warnings": path.warnings + self.data_warnings(path),
        }

    # ------------------------------------------------------------ segments
    def segments(self, path: Path, profile: str) -> list[Segment]:
        segs: list[Segment] = []
        dist = 0.0
        for e, a, b in path.steps:
            na, nb = path.nodes[a], path.nodes[b]
            cls = classify(e, self.aware)
            name = e.name if cls not in LEVEL_CLASSES else (e.structure_name or e.name)
            if cls in ("street", "path") and not name and self.aware:
                name = None
            key = (cls, name, e.under)
            t = self.router.travel_time(e, na, nb, profile)
            if not segs or (segs[-1].cls, segs[-1].name, segs[-1].under) != key:
                seg = Segment(cls, name, e.structure_name, e.under, start_m=dist)
                seg.coords.append(na.coord)
                seg.eles.append(self._ele(na, e))
                seg.terrains.append(na.terrain)
                segs.append(seg)
            seg = segs[-1]
            seg.coords.append(nb.coord)
            seg.eles.append(self._ele(nb, e))
            seg.terrains.append(nb.terrain)
            seg.length += e.length
            seg.time_s += t
            seg.edges.append(e)
            dist += e.length
        return self._merge_slivers(segs)

    def _ele(self, n, e: Edge) -> float:
        if not self.aware:
            return n.terrain  # baseline: DEM along the line, as ORS does with SRTM
        return n.ele if n.ele is not None else n.terrain

    def _merge_slivers(self, segs: list[Segment]) -> list[Segment]:
        """Unnamed footway slivers under 8 m between two pieces of the same
        kind are noise (sidewalk splits at driveways); fold them in."""
        out: list[Segment] = []
        for s in segs:
            if (out and s.length < 8 and s.cls in ("street", "path", "crossing")
                    and out[-1].cls in ("street", "path")):
                prev = out[-1]
                prev.coords += s.coords[1:]
                prev.eles += s.eles[1:]
                prev.terrains += s.terrains[1:]
                prev.length += s.length
                prev.time_s += s.time_s
                prev.edges += s.edges
                continue
            if out and out[-1].cls == s.cls and out[-1].name == s.name and out[-1].under == s.under:
                prev = out[-1]
                prev.coords += s.coords[1:]
                prev.eles += s.eles[1:]
                prev.terrains += s.terrains[1:]
                prev.length += s.length
                prev.time_s += s.time_s
                prev.edges += s.edges
                continue
            out.append(s)
        return self._merge_flights(out)

    def _merge_flights(self, segs: list[Segment]) -> list[Segment]:
        """Stairs mapped as several flights with landings between them read as
        one staircase to a walker: stairs, short landing, stairs -> stairs."""
        out: list[Segment] = []
        i = 0
        while i < len(segs):
            s = segs[i]
            if out and out[-1].cls == "stairs" and s.cls == "stairs":
                self._absorb(out[-1], s)
            elif (out and out[-1].cls == "stairs" and s.cls not in TRANSITIONS and s.length < 15
                  and i + 1 < len(segs) and segs[i + 1].cls == "stairs"):
                self._absorb(out[-1], s)
            else:
                out.append(s)
            i += 1
        return out

    @staticmethod
    def _absorb(a: Segment, b: Segment) -> None:
        a.coords += b.coords[1:]
        a.eles += b.eles[1:]
        a.terrains += b.terrains[1:]
        a.length += b.length
        a.time_s += b.time_s
        a.edges += b.edges

    # ------------------------------------------------------------ profile
    def profile(self, segs: list[Segment]) -> list[dict]:
        pts = []
        d0 = 0.0
        for s in segs:
            d = s.start_m
            for i in range(len(s.coords) - 1):
                a, b = s.coords[i], s.coords[i + 1]
                L = geo.dist(a, b)
                n = max(1, int(L // PROFILE_STEP_M))
                for k in range(n):
                    t = k / n
                    p = geo.lerp(a, b, t)
                    terr = self.terrain.sample(*p)
                    if self.aware and s.cls in ("street", "path", "crossing", "underpass"):
                        ele = max(terr, 1.0)  # ground: DEM is right (clamped over piers)
                    elif self.aware:
                        ele = s.eles[i] + (s.eles[i + 1] - s.eles[i]) * t
                    else:
                        ele = terr
                    pts.append({"distance_m": round(d + L * t, 1), "elevation_m": round(ele, 2),
                                "terrain_m": round(terr, 2), "class": s.cls})
                d += L
            d0 = d
        if segs:
            last = segs[-1]
            terr = self.terrain.sample(*last.coords[-1])
            pts.append({"distance_m": round(d0, 1), "elevation_m": round(last.eles[-1], 2),
                        "terrain_m": round(terr, 2), "class": last.cls})
        return pts

    # ------------------------------------------------------------ cues
    def basic_cues(self, segs: list[Segment]) -> list[dict]:
        """Stock turn-by-turn: names and turns only, no notion of level."""
        cues = []
        for i, s in enumerate(segs):
            label = s.name or ("the steps" if s.cls == "stairs" else "the footway")
            if i == 0:
                text = f"Head {_cardinal(s.bearing_in())} on {label}."
            else:
                prev = segs[i - 1]
                if s.name == prev.name and s.cls == prev.cls:
                    continue
                text = f"{_turn_phrase(geo.turn_angle(prev.bearing_out(), s.bearing_in()))} onto {label}."
            cues.append(_cue(s.start_m, s.coords[0], "turn" if i else "depart", text))
        end = segs[-1]
        cues.append(_cue(end.start_m + end.length, end.coords[-1], "arrive", "You have arrived."))
        return _dedupe(cues)

    def cues(self, segs: list[Segment]) -> list[dict]:
        cues: list[dict] = []
        for i, s in enumerate(segs):
            prev = segs[i - 1] if i else None
            nxt = next((x for x in segs[i + 1:] if x.cls not in TRANSITIONS), None)
            at = s.coords[0]
            if i == 0:
                lead = s
                if s.cls in ("street", "path", "crossing") and s.length < 20 and len(segs) > 1 \
                        and segs[1].cls in ("street", "path") and segs[1].name:
                    lead = segs[1]
                cues.append(_cue(0, at, "depart", self._depart(lead)))
                if s.cls in LEVEL_CLASSES:
                    cues += self._deck_cues(s, first=True)
                continue

            if s.cls in TRANSITIONS:
                text = self._transition(s, prev, nxt)
                if prev.cls in LEVEL_CLASSES and prev.length > 150 and s.climb < -0.5:
                    lead = 80 if prev.length > 400 else 40
                    k = _index_at(prev.coords, prev.length - lead)
                    verb = {"stairs": "take the stairs", "elevator": "take the elevator", "ramp": "take the ramp"}[s.cls]
                    if s.cls == "ramp" and all(e.inferred for e in s.edges):
                        verb = "take the stairs or ramp"
                    street = self.street_near(s.coords[-1])
                    cues.append(_cue(s.start_m - lead, prev.coords[k], "prepare",
                                     f"In {lead} m, {verb} down" + (f" to {street}." if street else ".")))
                cues.append(_cue(s.start_m, at, s.cls, text))
                continue

            if s.cls in LEVEL_CLASSES:
                climb_said = False
                if prev.cls not in TRANSITIONS and prev.cls not in LEVEL_CLASSES:
                    sentence = _climb_sentence(s, 300)
                    climb_said = bool(sentence)
                    cues.append(_cue(s.start_m, at, "enter-structure",
                                     f"Continue onto the {s.name or 'elevated walkway'}. "
                                     f"{sentence or 'It rises above the street.'}"))
                elif prev.cls in LEVEL_CLASSES and prev.name != s.name:
                    cues.append(_cue(s.start_m, at, "continue", f"Continue onto the {s.name}."))
                cues += self._deck_cues(s, climb_said=climb_said)
                continue

            if s.cls == "underpass":
                if s.under:
                    what = s.under if s.under.startswith(("a ", "an ")) else f"the {s.under}"
                    text = f"Pass beneath {what}."
                elif any(e.level < 0 or e.tags.get("tunnel") not in (None, "no") for e in s.edges):
                    text = "Go through the underpass."
                else:
                    text = "Continue through the covered passage."
                cues.append(_cue(s.start_m, at, "underpass", text))
                continue

            if prev.cls in LEVEL_CLASSES:
                street = self.street_near(at)
                cues.append(_cue(s.start_m, at, "exit-structure",
                                 f"The {prev.name or 'walkway'} comes down to street level"
                                 + (f" at {street}." if street else ".")))
                continue

            if s.cls == "crossing":
                if s.length >= 6:
                    cues.append(_cue(s.start_m, at, "crossing", "Cross the street at the crosswalk."))
                continue

            if s.start_m < 20 and i == 1 and segs[0].length < 20:
                continue  # folded into the depart cue
            if s.name and (prev.name != s.name or prev.cls == "crossing"):
                angle = geo.turn_angle(prev.bearing_out(), s.bearing_in())
                cues.append(_cue(s.start_m, at, "turn", f"{_turn_phrase(angle)} onto {s.name}."))
            elif not s.name and prev.name and s.length > 40:
                angle = geo.turn_angle(prev.bearing_out(), s.bearing_in())
                if abs(angle) > 35:
                    cues.append(_cue(s.start_m, at, "turn", f"{_turn_phrase(angle)} onto the footpath."))

        end = segs[-1]
        where = (f"on the {end.name}" if end.cls in LEVEL_CLASSES and end.name
                 else "at street level")
        cues.append(_cue(end.start_m + end.length, end.coords[-1], "arrive", f"You have arrived, {where}."))
        return _dedupe(sorted(cues, key=lambda c: c["distance_m"]))

    def _depart(self, s: Segment) -> str:
        if s.cls in LEVEL_CLASSES:
            above = s.eles[0] - max(s.terrains[0], 0.0)
            under = "the river" if s.terrains[0] < 0 else "the street"
            return (f"Start on the {s.name or 'elevated walkway'}, about {above:.0f} m above {under}. "
                    f"Head {_cardinal(s.bearing_in())}.")
        name = s.name or ("the stairs" if s.cls == "stairs" else "the sidewalk")
        return f"Head {_cardinal(s.bearing_in())} on {name}."

    def _transition(self, s: Segment, prev: Segment | None, nxt: Segment | None) -> str:
        dz = s.climb
        up = dz > 0.5
        down = dz < -0.5
        low_end = s.coords[0] if up else s.coords[-1]
        street = self.street_near(low_end)
        at = f" at {street}" if street else ""
        verb = {"stairs": "Take the stairs", "elevator": "Take the elevator", "ramp": "Take the ramp"}[s.cls]
        if s.cls == "ramp" and all(e.inferred for e in s.edges):
            verb = "Take the stairs or ramp"  # mapped as a plain footway; we can't tell which
        target = nxt.name if nxt and nxt.cls in LEVEL_CLASSES else None
        if up and target:
            return f"{verb} up to the {target}{at}. You'll climb about {dz:.0f} m."
        if down and prev and prev.cls in LEVEL_CLASSES and (not nxt or nxt.cls not in LEVEL_CLASSES):
            return f"{verb} down to street level{at}, about {-dz:.0f} m."
        if up:
            return f"{verb} up, about {dz:.0f} m."
        if down:
            return f"{verb} down, about {-dz:.0f} m."
        return f"{verb}."

    def _deck_cues(self, s: Segment, first: bool = False, climb_said: bool = False) -> list[dict]:
        """Cues along a structure: how long you stay on it, where it climbs,
        its high point, and the exit coming up."""
        out = []
        if s.length > 300 and not first:
            mins = s.time_s / 60
            out.append(_cue(s.start_m + 1, s.coords[0], "info",
                            f"Stay on the {s.name or 'walkway'} for {_fmt_dist(s.length)}"
                            f" (about {mins:.0f} min)."))
        # crest: highest point strictly inside the segment with real climb either side
        eles = s.eles
        k = max(range(len(eles)), key=lambda i: eles[i])
        if 0 < k < len(eles) - 1 and eles[k] - eles[0] > 4 and eles[k] - eles[-1] > 4:
            d = s.start_m + _along(s.coords, k)
            under = "the river" if s.terrains[k] < 0 else "the street"
            above = eles[k] - max(s.terrains[k], 0.0)
            out.append(_cue(d, s.coords[k], "crest",
                            f"You're at the highest point, about {above:.0f} m above {under}. "
                            f"The path descends gradually from here."))
        sentence = None if climb_said else _climb_sentence(s, 300)
        if sentence and "level" not in sentence and s.length > 150:
            out.append(_cue(s.start_m + 2, s.coords[min(1, len(s.coords) - 1)], "info",
                            f"Continue along the {s.name or 'walkway'}. {sentence}"))
        return out

    # ------------------------------------------------------------ outputs
    def summary(self, segs: list[Segment], prof: list[dict], path: Path) -> dict:
        ascent = descent = 0.0
        ref = prof[0]["elevation_m"] if prof else 0.0
        for p in prof:  # hysteresis of 1 m so DEM noise doesn't count as climbing
            d = p["elevation_m"] - ref
            if d > 1.0:
                ascent += d
                ref = p["elevation_m"]
            elif d < -1.0:
                descent -= d
                ref = p["elevation_m"]
        by_class: dict[str, float] = {}
        for s in segs:
            by_class[s.cls] = by_class.get(s.cls, 0.0) + s.length
        eles = [p["elevation_m"] for p in prof] or [0.0]
        return {
            "distance_m": round(sum(s.length for s in segs), 1),
            "duration_s": round(sum(s.time_s for s in segs)),
            "ascent_m": round(ascent, 1),
            "descent_m": round(descent, 1),
            "max_elevation_m": round(max(eles), 1),
            "min_elevation_m": round(min(eles), 1),
            "length_by_class_m": {k: round(v, 1) for k, v in sorted(by_class.items(), key=lambda kv: -kv[1])},
            "stairs": sum(1 for s in segs if s.cls == "stairs"),
            "elevators": sum(1 for s in segs if s.cls == "elevator"),
            "structures_used": sorted({s.name for s in segs if s.cls in LEVEL_CLASSES and s.name}),
        }

    def seg_json(self, s: Segment) -> dict:
        return {
            "class": s.cls, "name": s.name, "under": s.under,
            "start_m": round(s.start_m, 1), "length_m": round(s.length, 1),
            "ele_start_m": round(s.eles[0], 1), "ele_end_m": round(s.eles[-1], 1),
            "osm_ways": sorted({e.way_id for e in s.edges if e.way_id}),
        }

    def geojson(self, segs: list[Segment], cues: list[dict]) -> dict:
        feats = []
        for i, s in enumerate(segs):
            feats.append({"type": "Feature",
                          "geometry": {"type": "LineString", "coordinates": [[lon, lat] for lat, lon in s.coords]},
                          "properties": {"index": i, **self.seg_json(s)}})
        for c in cues:
            feats.append({"type": "Feature",
                          "geometry": {"type": "Point", "coordinates": [c["lon"], c["lat"]]},
                          "properties": {"cue": c["text"], "type": c["type"], "distance_m": c["distance_m"]}})
        return {"type": "FeatureCollection", "features": feats}

    def data_warnings(self, path: Path) -> list[str]:
        out = []
        if any(e.inferred and e.kind == "elevator" for e, _, _ in path.steps):
            out.append("Route uses an elevator that OSM maps as a free-standing node; its connection was inferred.")
        if any(e.inferred and e.kind == "ramp" for e, _, _ in path.steps):
            out.append("Route uses a connector mapped as a plain footway that changes level too steeply "
                       "to be one; it is probably stairs or a ramp (unverified).")
        healed = sorted({e.way_id for e, _, _ in path.steps if e.healed})
        if healed:
            out.append(f"Route uses ways whose bridge/layer tags were missing and inferred: {healed}")
        return out


# ------------------------------------------------------------ text helpers
def _cue(d: float, p, kind: str, text: str) -> dict:
    return {"distance_m": round(d, 1), "lat": round(p[0], 6), "lon": round(p[1], 6), "type": kind, "text": text}


PRIORITY = {"depart": 9, "arrive": 9, "stairs": 8, "elevator": 8, "ramp": 8, "enter-structure": 7,
            "exit-structure": 7, "prepare": 6, "crest": 6, "info": 5, "continue": 4, "turn": 3,
            "underpass": 2, "crossing": 1}


def _dedupe(cues: list[dict], gap_m: float = 10.0) -> list[dict]:
    """Drop repeats, and when two cues fall within gap_m keep the one that
    matters more (a staircase beats the underpass you walk through to reach it)."""
    out: list[dict] = []
    for c in cues:
        if out and out[-1]["text"] == c["text"]:
            continue
        if out and c["distance_m"] - out[-1]["distance_m"] < gap_m:
            if PRIORITY.get(c["type"], 0) > PRIORITY.get(out[-1]["type"], 0) and out[-1]["type"] not in ("depart",):
                out[-1] = c
                continue
            if PRIORITY.get(c["type"], 0) <= 3:
                continue
        out.append(c)
    return out


def _index_at(coords, metres) -> int:
    d = 0.0
    for i in range(1, len(coords)):
        d += geo.dist(coords[i - 1], coords[i])
        if d >= metres:
            return i
    return len(coords) - 1


def _along(coords, k) -> float:
    return sum(geo.dist(coords[i], coords[i + 1]) for i in range(k))


def _cardinal(b: float) -> str:
    return ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"][int((b + 22.5) // 45) % 8]


def _turn_phrase(angle: float) -> str:
    a = abs(angle)
    side = "right" if angle > 0 else "left"
    if a < 25:
        return "Continue"
    if a < 60:
        return f"Bear {side}"
    if a < 150:
        return f"Turn {side}"
    return f"Turn sharp {side}"


def _fmt_dist(m: float) -> str:
    return f"{m / 1000:.1f} km" if m >= 1000 else f"{round(m / 10) * 10:.0f} m"


def _climb_sentence(s: Segment, window: float) -> str | None:
    """Describe the climb over the first `window` metres of a segment."""
    d, k = 0.0, 0
    for k in range(1, len(s.coords)):
        d += geo.dist(s.coords[k - 1], s.coords[k])
        if d >= window:
            break
    if d < 20:
        return None
    dz = s.eles[k] - s.eles[0]
    grade = dz / d
    if abs(dz) < 2:
        return "The path stays level."
    word = "gently" if abs(grade) < 0.02 else "gradually" if abs(grade) < 0.05 else "steadily" if abs(grade) < 0.08 else "steeply"
    verb = "climbs" if dz > 0 else "descends"
    return f"The path {verb} {word} ahead, about {abs(dz):.0f} m over the next {_fmt_dist(d)}."
