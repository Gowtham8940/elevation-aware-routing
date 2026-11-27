def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_route_get_contract(client):
    r = client.get("/api/route", params={"origin": "40.7393,-74.0081", "destination": "40.7522,-74.0009",
                                         "mode": "elevation_aware", "prefer": "elevated"})
    assert r.status_code == 200
    body = r.json()
    for key in ("summary", "route", "segments", "elevation_profile", "cues", "warnings"):
        assert key in body
    assert body["route"]["type"] == "FeatureCollection"
    assert any(f["geometry"]["type"] == "LineString" for f in body["route"]["features"])
    assert {"distance_m", "elevation_m", "terrain_m", "class"} <= set(body["elevation_profile"][0])


def test_route_post(client):
    r = client.post("/api/route", json={"origin": [40.7127, -74.0044], "destination": [40.6999, -73.9900],
                                        "mode": "standard"})
    assert r.status_code == 200 and r.json()["mode"] == "standard"


def test_compare_has_all_modes(client):
    r = client.get("/api/compare", params={"origin": "40.7127,-74.0044", "destination": "40.6999,-73.9900"})
    assert set(r.json()) == {"standard", "planar2d", "elevation_aware"}


def test_bad_input(client):
    assert client.get("/api/route", params={"origin": "x", "destination": "1,2"}).status_code == 400
    assert client.get("/api/route", params={"origin": "40.0,-74.5", "destination": "40.0,-74.5"}).status_code == 404


def test_data_quality(client):
    body = client.get("/api/data-quality").json()
    assert body["vertical_conflicts"] and body["healed_ways"]
