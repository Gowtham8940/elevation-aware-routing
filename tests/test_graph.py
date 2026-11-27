"""Unit-level checks on the preprocessing, against the real OSM extract."""
from app.router import RouteRequest


def aware(engine):
    return engine.graphs["elevation_aware"]


def test_tenth_avenue_glue_is_cut(engine):
    """OSM way 277945780 (layer=2 deck plaza) shares nodes with 10th Avenue."""
    g = aware(engine)
    hits = [c for c in g.report["vertical_conflicts"] if 277945780 in c["deck_ways"]]
    assert hits and all("10th Avenue" in c["ground_names"] for c in hits)
    for n in g.nodes.values():
        ways = {g.edges[e].way_id for e in g.adj[n.id]}
        assert not ({277945780, 194923800} <= ways), "deck plaza still joined to 10th Avenue"


def test_standard_graph_keeps_osm_topology(engine):
    g = engine.graphs["standard"]
    joined = any({277945780, 194923800} <= {g.edges[e].way_id for e in g.adj[n]} for n in g.nodes)
    assert joined, "baseline should reproduce the OSM error"


def test_unattached_highline_elevators_repaired(engine):
    rep = aware(engine).report["unattached_elevators"]
    repaired = {r["node"] for r in rep if r["repaired"]}
    assert {5208498559, 5208498560} <= repaired


def test_elevator_nodes_split_per_level(engine):
    g = aware(engine)
    assert any(s["node"] == 2823833584 for s in g.report["split_elevators"])
    for e in g.edges.values():
        if e.kind == "elevator":
            assert e.u != e.v


def test_highline_deck_height(engine):
    """Deck sits ~5-10 m above the street along its length (published: 18-30 ft)."""
    g = aware(engine)
    heights = [g.nodes[n].ele - g.nodes[n].terrain
               for e in g.edges.values() if e.structure_name == "High Line" and e.elevated and e.kind == "walk"
               for n in (e.u, e.v)]
    heights.sort()
    median = heights[len(heights) // 2]
    assert 6.0 <= median <= 11.0, median


def test_brooklyn_bridge_is_bridge_and_highline_is_elevated(engine):
    g = aware(engine)
    kinds = {}
    for e in g.edges.values():
        if e.structure_name in ("High Line", "Brooklyn Bridge Promenade") and e.elevated and e.kind == "walk":
            kinds.setdefault(e.structure_name, set()).add(e.structure)
    assert kinds["High Line"] == {"elevated"}
    assert kinds["Brooklyn Bridge Promenade"] == {"bridge"}


def test_planar_baseline_links_levels(engine):
    assert len(engine.graphs["planar2d"].report["planar_cross_level_links"]) > 50


def test_step_free_never_uses_stairs(engine):
    r = engine.route(RouteRequest((40.74240, -74.00480), (40.75380, -74.00220),
                                  mode="elevation_aware", profile="step_free", prefer="elevated"))
    assert r["summary"]["stairs"] == 0


def test_bridge_profile_never_reads_riverbed(engine):
    r = engine.route(RouteRequest((40.71270, -74.00440), (40.69990, -73.99000)))
    bridge = [p for p in r["elevation_profile"] if p["class"] == "bridge"]
    assert bridge and min(p["elevation_m"] for p in bridge) > 5
