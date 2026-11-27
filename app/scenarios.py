"""Validation scenarios with machine-checked expectations.

Each scenario runs every mode. `checks` apply to the elevation-aware result;
`baseline_failure` documents what stock routing gets wrong, and is checked
too, so the comparison in the README is reproducible rather than anecdotal.
"""
from __future__ import annotations

import copy
from functools import lru_cache

from .router import RouteRequest

DECK = {"elevated-path", "bridge"}
TRANSITIONS = {"stairs", "elevator", "ramp"}

# A GPS fix for someone on the High Line deck where it crosses West 16th St,
# 4 m off the deck centreline (well inside phone GPS error in Manhattan).
HL_OVER_W16 = (40.743340, -74.006930)

SCENARIOS = [
    {
        "id": "highline-along",
        "title": "Walk along the High Line",
        "story": "A walker already on the High Line, standing on the deck above West 16th St, heads north to 30th St.",
        "origin": HL_OVER_W16, "destination": (40.75290, -74.00200),
        "params": {"origin_level": "elevated", "destination_level": "elevated"},
        "checks": ["only_deck", "no_stairs", "uses:High Line", "min_clearance>=4"],
        "baseline_failure": {"mode": "standard", "expect": "starts_on_street",
                             "note": "Nearest-edge snapping puts the walker on West 16th St below, "
                                     "then sends them up the stairs they are already above."},
    },
    {
        "id": "highline-enter-exit",
        "title": "Enter and leave the High Line mid-route",
        "story": "Chelsea Market to the Vessel, preferring the High Line for the walk.",
        "origin": (40.74240, -74.00480), "destination": (40.75380, -74.00220),
        "params": {"prefer": "elevated"},
        "checks": ["uses:High Line", "valid_level_changes", "deck_clearance>=3",
                   "has_cue:Take the stairs up to the High Line"],
        "baseline_failure": {"mode": "standard", "expect": "invalid_level_change",
                             "note": "OSM way 277945780 (a layer=2 deck plaza) shares two nodes with 10th Avenue, "
                                     "so the stock graph walks from 10th Avenue onto the deck with no stairs."},
    },
    {
        "id": "highline-step-free",
        "title": "Step-free access to the High Line",
        "story": "Same trip for a wheelchair user: only elevators or ramps may be used.",
        "origin": (40.74240, -74.00480), "destination": (40.75380, -74.00220),
        "params": {"prefer": "elevated", "profile": "step_free"},
        "checks": ["uses:High Line", "no_stairs", "uses_class:elevator", "valid_level_changes",
                   "deck_clearance>=3"],
        "baseline_failure": {"mode": "standard", "expect": "invalid_level_change",
                             "note": "Stock step-free routing 'succeeds' through the same 10th Avenue mapping "
                                     "error, a level change that does not exist."},
    },
    {
        "id": "brooklyn-bridge",
        "title": "Brooklyn Bridge, Manhattan to Brooklyn",
        "story": "City Hall to Cadman Plaza across the promenade.",
        "origin": (40.71270, -74.00440), "destination": (40.69990, -73.99000),
        "params": {},
        "checks": ["uses:Brooklyn Bridge Promenade", "class_len:bridge>=1500", "max_ele_between:35:46",
                   "has_cue:highest point"],
        "baseline_failure": {"mode": "standard", "expect": "profile_below_zero",
                             "note": "Sampling a bare-earth DEM along the promenade reads the East River bed: "
                                     "the baseline profile dips below 0 m mid-span instead of climbing to ~41 m."},
    },
    {
        "id": "dumbo-under-bridge",
        "title": "Dumbo, beneath the Brooklyn Bridge (bridge must not be used)",
        "story": "Dock St, directly under the bridge approach, to Cadman Plaza East. The bridge is overhead "
                 "the whole way but there is no way onto it from Dock St.",
        "origin": (40.702656, -73.992573), "destination": (40.70060, -73.99000),
        "params": {},
        "checks": ["no_deck", "uses_class:underpass", "has_cue:Pass beneath the Brooklyn Bridge"],
        "baseline_failure": {"mode": "planar2d", "expect": "uses_structure",
                             "note": "Treating every crossing as a junction lets the route climb from Dock St "
                                     "straight onto the promenade ~13 m overhead."},
    },
    {
        "id": "planar-shortcut",
        "title": "Overlapping paths are not connected (naive 2D)",
        "story": "Rose St to Frankfort St in Manhattan, passing beneath the bridge approach.",
        "origin": (40.71070, -74.00290), "destination": (40.70960, -74.00100),
        "params": {},
        "checks": ["no_deck"],
        "baseline_failure": {"mode": "planar2d", "expect": "uses_structure",
                             "note": "A network built from line geometry joins the promenade to the streets "
                                     "it crosses, so the route climbs onto the bridge with no stairs."},
    },
    {
        "id": "degraded-tags",
        "title": "Missing bridge/layer tags on the High Line",
        "story": "Same as 'walk along the High Line', but bridge and layer are deleted from every "
                 "second High Line way to simulate incomplete mapping.",
        "origin": HL_OVER_W16, "destination": (40.75290, -74.00200),
        "params": {"origin_level": "elevated", "destination_level": "elevated"},
        "variant": "strip_alternate_highline_tags",
        "checks": ["only_deck", "no_stairs", "min_clearance>=4"],
        "baseline_failure": None,
    },
    {
        "id": "degraded-tags-and-names",
        "title": "Missing tags AND names (known limitation)",
        "story": "As above, but the stripped ways also lose their name. Healing has nothing to go on.",
        "origin": HL_OVER_W16, "destination": (40.75290, -74.00200),
        "params": {"origin_level": "elevated", "destination_level": "elevated"},
        "variant": "strip_alternate_highline_tags_and_names",
        "checks": ["only_deck", "no_stairs", "min_clearance>=4"],
        "expected_to_fail": True,
        "baseline_failure": None,
    },
]


# ------------------------------------------------------------ data variants
def _variant_osm(base_osm, name: str):
    osm = copy.deepcopy(base_osm)
    hl = sorted((w for w in osm.ways if w.tags.get("name") == "High Line"), key=lambda w: w.id)
    for i, w in enumerate(hl):
        if i % 2 == 0:
            continue
        w.tags = {k: v for k, v in w.tags.items() if k not in ("bridge", "layer")}
        if name.endswith("and_names"):
            w.tags.pop("name", None)
    return osm


@lru_cache(maxsize=4)
def variant_engine(name: str):
    from .api import engine as base  # reuse loaded data
    from .engine import Engine
    return Engine(osm=_variant_osm(base.osm, name))


# ------------------------------------------------------------ checks
def _check(rule: str, r: dict) -> tuple[bool, str]:
    if "error" in r:
        return False, r["error"]
    segs = r["segments"]
    s = r["summary"]
    classes = [x["class"] for x in segs]
    if rule == "only_deck":
        bad = sorted({c for c in classes if c not in DECK})
        return not bad, f"classes off the deck: {bad}" if bad else "every segment is on the deck"
    if rule == "no_deck":
        used = [x["name"] for x in segs if x["class"] in DECK]
        return not used, f"used structure(s): {used}" if used else "no elevated structure used"
    if rule == "no_stairs":
        return s["stairs"] == 0, f"{s['stairs']} stair segment(s)"
    if rule.startswith("uses:"):
        name = rule[5:]
        return name in s["structures_used"], f"structures used: {s['structures_used']}"
    if rule.startswith("uses_class:"):
        c = rule[11:]
        return c in classes, f"classes: {sorted(set(classes))}"
    if rule.startswith("class_len:"):
        c, v = rule[10:].split(">=")
        got = s["length_by_class_m"].get(c, 0)
        return got >= float(v), f"{c} length {got} m"
    if rule.startswith("min_clearance>="):
        v = float(rule[15:])
        lo = min(p["elevation_m"] - max(p["terrain_m"], 0.0) for p in r["elevation_profile"])
        return lo >= v, f"lowest height above terrain {lo:.1f} m"
    if rule.startswith("deck_clearance>="):
        # A deck dragged down to the street mid-structure is the signature of a
        # deck wrongly joined to a street below (the elevation solve treats the
        # bogus junction as a place where the structure meets the ground).
        v = float(rule[16:])
        pts = [p for p in r["elevation_profile"] if p["class"] in DECK]
        lo = min((p["elevation_m"] - max(p["terrain_m"], 0.0) for p in pts), default=99.0)
        return lo >= v, f"lowest deck clearance {lo:.1f} m"
    if rule.startswith("min_ele>="):
        v = float(rule[9:])
        return s["min_elevation_m"] >= v, f"min elevation {s['min_elevation_m']} m"
    if rule.startswith("max_ele<="):
        v = float(rule[9:])
        return s["max_elevation_m"] <= v, f"max elevation {s['max_elevation_m']} m"
    if rule.startswith("max_ele_between:"):
        lo, hi = (float(x) for x in rule[16:].split(":"))
        return lo <= s["max_elevation_m"] <= hi, f"max elevation {s['max_elevation_m']} m"
    if rule.startswith("has_cue:"):
        text = rule[8:]
        return any(text in c["text"] for c in r["cues"]), "cue present" if any(
            text in c["text"] for c in r["cues"]) else f"no cue containing '{text}'"
    if rule == "valid_level_changes":
        bad = invalid_level_changes(r)
        return not bad, "every level change uses stairs, an elevator, a ramp or a deck end" if not bad else bad
    raise ValueError(rule)


def invalid_level_changes(r: dict) -> str | None:
    """Between a ground segment and a deck segment there must be a transition
    (or the deck must come down to grade, i.e. its end elevation ~ ground)."""
    segs = r["segments"]
    for a, b in zip(segs, segs[1:]):
        jump = abs(a["ele_end_m"] - b["ele_start_m"])
        if jump > 2.0:
            return f"jump of {jump:.1f} m between {a['class']} '{a['name']}' and {b['class']} '{b['name']}'"
    return None


def _baseline_check(expect: str, r: dict) -> tuple[bool, str]:
    """Does the baseline exhibit the documented failure? Judged against the
    elevation-aware graph's knowledge of which OSM ways are decks."""
    if "error" in r:
        return False, r["error"]
    segs = r["segments"]
    from .api import engine
    deck_ways = engine_deck_ways(engine)
    on_deck = [bool(set(x["osm_ways"]) & deck_ways) for x in segs]
    if expect == "starts_on_street":
        ok = not on_deck[0]
        return ok, f"first segment: {segs[0]['class']} '{segs[0]['name']}'"
    if expect == "uses_structure":
        names = [x["name"] for x, d in zip(segs, on_deck) if d]
        return bool(names), f"segments on a deck: {names}"
    if expect == "profile_below_zero":
        lo = min(p["elevation_m"] for p in r["elevation_profile"])
        return lo < 0, f"lowest profile point {lo} m"
    if expect == "invalid_level_change":
        for a, da, b, db in zip(segs, on_deck, segs[1:], on_deck[1:]):
            if da != db and a["class"] != "stairs" and b["class"] != "stairs":
                ways = (set(a["osm_ways"]) | set(b["osm_ways"])) & {277945780, 194923800}
                return True, f"steps from '{a['name']}' to '{b['name']}' without stairs (ways {sorted(ways) or 'n/a'})"
        return False, "no level change without stairs"
    raise ValueError(expect)


_DECK_CACHE: dict[int, set[int]] = {}


def engine_deck_ways(engine) -> set[int]:
    key = id(engine)
    if key not in _DECK_CACHE:
        g = engine.graphs["elevation_aware"]
        _DECK_CACHE[key] = {e.way_id for e in g.edges.values() if e.elevated and e.way_id}
    return _DECK_CACHE[key]


def evaluate(engine, s: dict) -> dict:
    eng = variant_engine(s["variant"]) if s.get("variant") else engine
    results = {}
    for mode in ("standard", "planar2d", "elevation_aware"):
        results[mode] = eng.try_route(RouteRequest(tuple(s["origin"]), tuple(s["destination"]), mode=mode,
                                                   **s["params"]))
    checks = []
    for rule in s["checks"]:
        ok, detail = _check(rule, results["elevation_aware"])
        checks.append({"check": rule, "passed": ok, "detail": detail})
    passed = all(c["passed"] for c in checks)
    out = {k: v for k, v in s.items() if k != "checks"}
    out.update({"checks": checks, "passed": passed, "results": results})
    if s.get("baseline_failure"):
        bf = s["baseline_failure"]
        ok, detail = _baseline_check(bf["expect"], results[bf["mode"]])
        out["baseline_failure"] = {**bf, "reproduced": ok, "detail": detail}
    return out


# ------------------------------------------------------------ snapping audit
def snapping_audit(engine, structure: str = "High Line", spacing_m: float = 25.0,
                   offsets_m=(0.0, 3.0, -3.0, 6.0, -6.0)) -> dict:
    """Sample GPS fixes along a deck (centreline plus lateral offsets standing
    in for GPS error) and count how often each mode snaps to the wrong level.
    standard: nearest edge.  aware: auto (assumes street in overlap zones)
    and with the level known (origin_level=elevated)."""
    from . import geo
    g = engine.graphs["elevation_aware"]
    pts = []
    for e in g.edges.values():
        if not (e.elevated and e.kind == "walk" and e.structure_name == structure):
            continue
        a, b = g.nodes[e.u].coord, g.nodes[e.v].coord
        L = e.length
        brg = geo.bearing(a, b)
        for k in range(int(L // spacing_m) + 1):
            p = geo.lerp(a, b, min(1.0, (k * spacing_m + spacing_m / 2) / L))
            for off in offsets_m:
                pts.append(_offset(p, brg + 90, off))
    deck_ways = engine_deck_ways(engine)
    std = engine.routers["standard"]
    aw = engine.routers["elevation_aware"]
    wrong_std = wrong_auto = wrong_known = 0
    for p in pts:
        c = std.candidates(p)
        if c and c[0].edge.way_id not in deck_ways:
            wrong_std += 1
        w: list = []
        try:
            if not aw.snap(p, "auto", "origin", w).edge.elevated:
                wrong_auto += 1
            if not aw.snap(p, "elevated", "origin", w).edge.elevated:
                wrong_known += 1
        except Exception:
            wrong_auto += 1
            wrong_known += 1
    n = len(pts) or 1
    return {"structure": structure, "samples": len(pts), "offsets_m": list(offsets_m),
            "standard_wrong_level_pct": round(100 * wrong_std / n, 1),
            "aware_auto_street_assumed_pct": round(100 * wrong_auto / n, 1),
            "aware_level_known_wrong_pct": round(100 * wrong_known / n, 1)}


def _offset(p, bearing_deg: float, metres: float):
    import math
    from . import geo
    r = math.radians(bearing_deg)
    return (p[0] + metres * math.cos(r) / geo.M_PER_DEG_LAT,
            p[1] + metres * math.sin(r) / geo.m_per_deg_lon(p[0]))
