"""HTTP API.

GET  /api/route        one route in one mode
POST /api/route        same, JSON body
GET  /api/compare      the same request in every mode, side by side
GET  /api/scenarios    the validation scenarios; /api/scenarios/{id} runs one
GET  /api/data-quality what the preprocessing found and repaired in OSM
GET  /                 comparison map
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .engine import MODES, Engine
from .router import NoRoute, RouteRequest
from .scenarios import SCENARIOS, evaluate

WEB = Path(__file__).resolve().parent.parent / "web"
engine = Engine()
app = FastAPI(title="Elevation-aware pedestrian routing", version="0.1.0",
              description="Compare stock 2D pedestrian routing with a level-aware router "
                          "on the High Line and Brooklyn Bridge.")

Mode = Literal["standard", "planar2d", "elevation_aware"]
Profile = Literal["walk", "step_free"]
Prefer = Literal["none", "elevated", "ground"]
Level = Literal["auto", "ground", "elevated"]


def parse_point(value: str, name: str) -> tuple[float, float]:
    try:
        lat, lon = (float(v) for v in value.split(","))
    except ValueError:
        raise HTTPException(400, f"{name} must be 'lat,lon'")
    return lat, lon


class RouteBody(BaseModel):
    origin: tuple[float, float] = Field(..., examples=[[40.7393, -74.0081]])
    destination: tuple[float, float] = Field(..., examples=[[40.7522, -74.0009]])
    mode: Mode = "elevation_aware"
    profile: Profile = "walk"
    prefer: Prefer = "none"
    origin_level: Level = "auto"
    destination_level: Level = "auto"


def run(req: RouteRequest) -> dict:
    try:
        return engine.route(req)
    except NoRoute as exc:
        raise HTTPException(404, str(exc))


@app.get("/api/health")
def health():
    return {"status": "ok", "build_seconds": engine.build_seconds,
            "graphs": {m: g.stats() for m, g in engine.graphs.items()}}


@app.get("/api/route")
def route(origin: str = Query(..., examples=["40.7393,-74.0081"]),
          destination: str = Query(..., examples=["40.7522,-74.0009"]),
          mode: Mode = "elevation_aware", profile: Profile = "walk", prefer: Prefer = "none",
          origin_level: Level = "auto", destination_level: Level = "auto"):
    return run(RouteRequest(parse_point(origin, "origin"), parse_point(destination, "destination"),
                            mode, profile, prefer, origin_level, destination_level))


@app.post("/api/route")
def route_post(body: RouteBody):
    return run(RouteRequest(tuple(body.origin), tuple(body.destination), body.mode, body.profile,
                            body.prefer, body.origin_level, body.destination_level))


@app.get("/api/compare")
def compare(origin: str, destination: str, profile: Profile = "walk", prefer: Prefer = "none",
            origin_level: Level = "auto", destination_level: Level = "auto"):
    o, d = parse_point(origin, "origin"), parse_point(destination, "destination")
    return {m: engine.try_route(RouteRequest(o, d, m, profile, prefer, origin_level, destination_level))
            for m in MODES}


@app.get("/api/scenarios")
def scenarios():
    return [{k: v for k, v in s.items() if k != "checks"} for s in SCENARIOS]


@app.get("/api/scenarios/{sid}")
def scenario(sid: str):
    s = next((s for s in SCENARIOS if s["id"] == sid), None)
    if s is None:
        raise HTTPException(404, f"unknown scenario {sid}")
    return evaluate(engine, s)


@app.get("/api/data-quality")
def data_quality():
    return engine.data_quality()


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


app.mount("/static", StaticFiles(directory=WEB), name="static")
