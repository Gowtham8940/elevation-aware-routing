"""Bare-earth terrain from AWS Terrain Tiles (terrarium PNG encoding).

elevation_m = R * 256 + G + B / 256 - 32768

In the US the tiles come from USGS 3DEP. They describe the ground, not the
structures on it: the High Line deck and the Brooklyn Bridge are invisible in
this surface, and over the East River the value is bathymetry (negative).
That is exactly the failure a naive "sample the DEM along the route" approach
inherits, and why structure elevations are modelled separately (structures.py).
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image

TILE = 256


class Terrain:
    def __init__(self, tile_dirs: list[Path]):
        self.tiles: dict[tuple[int, int], np.ndarray] = {}
        self.zoom: int | None = None
        for d in tile_dirs:
            for p in sorted(Path(d).glob("*.png")):
                z, x, y = (int(v) for v in p.stem.split("_"))
                if self.zoom is None:
                    self.zoom = z
                rgb = np.asarray(Image.open(p).convert("RGB"), dtype=np.float32)
                self.tiles[(x, y)] = rgb[..., 0] * 256 + rgb[..., 1] + rgb[..., 2] / 256 - 32768
        if self.zoom is None:
            raise FileNotFoundError(f"no terrain tiles in {tile_dirs}")
        self.scale = TILE * 2**self.zoom

    def _pixel(self, px: int, py: int) -> float | None:
        tile = self.tiles.get((px // TILE, py // TILE))
        if tile is None:
            return None
        return float(tile[py % TILE, px % TILE])

    def sample(self, lat: float, lon: float) -> float:
        """Bilinear sample in metres (NAVD88-ish). 0.0 outside coverage."""
        fx = (lon + 180.0) / 360.0 * self.scale - 0.5
        fy = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * self.scale - 0.5
        x0, y0 = int(math.floor(fx)), int(math.floor(fy))
        tx, ty = fx - x0, fy - y0
        vals = [self._pixel(x0 + dx, y0 + dy) for dy in (0, 1) for dx in (0, 1)]
        if any(v is None for v in vals):
            v = next((v for v in vals if v is not None), None)
            return 0.0 if v is None else v
        v00, v10, v01, v11 = vals
        top = v00 + (v10 - v00) * tx
        bot = v01 + (v11 - v01) * tx
        return top + (bot - top) * ty

    @property
    def resolution_m(self) -> float:
        return 40_075_016.7 * math.cos(math.radians(40.73)) / self.scale
