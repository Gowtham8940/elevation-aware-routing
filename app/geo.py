"""Small planar-geometry helpers. Distances in metres, coordinates (lat, lon).

At city scale an equirectangular projection around the point of interest is
accurate to well under a metre, which is all routing and snapping need.
"""
from __future__ import annotations

import math

EARTH_R = 6_371_008.8
M_PER_DEG_LAT = math.pi * EARTH_R / 180.0


def m_per_deg_lon(lat: float) -> float:
    return M_PER_DEG_LAT * math.cos(math.radians(lat))


def dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = (a[0] + b[0]) / 2
    dx = (b[1] - a[1]) * m_per_deg_lon(lat)
    dy = (b[0] - a[0]) * M_PER_DEG_LAT
    return math.hypot(dx, dy)


def bearing(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Compass bearing a->b in degrees, 0 = north, clockwise."""
    lat = (a[0] + b[0]) / 2
    dx = (b[1] - a[1]) * m_per_deg_lon(lat)
    dy = (b[0] - a[0]) * M_PER_DEG_LAT
    return (math.degrees(math.atan2(dx, dy)) + 360) % 360


def turn_angle(b_in: float, b_out: float) -> float:
    """Signed turn in degrees, positive = right."""
    return (b_out - b_in + 540) % 360 - 180


def lerp(a: tuple[float, float], b: tuple[float, float], t: float) -> tuple[float, float]:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def project_point(p, a, b) -> tuple[float, float]:
    """Project p onto segment ab. Returns (t in [0,1], distance in metres)."""
    lat = p[0]
    kx = m_per_deg_lon(lat)
    ax, ay = (a[1] - p[1]) * kx, (a[0] - p[0]) * M_PER_DEG_LAT
    bx, by = (b[1] - p[1]) * kx, (b[0] - p[0]) * M_PER_DEG_LAT
    dx, dy = bx - ax, by - ay
    seg2 = dx * dx + dy * dy
    t = 0.0 if seg2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / seg2))
    cx, cy = ax + t * dx, ay + t * dy
    return t, math.hypot(cx, cy)


def segment_intersection(a, b, c, d) -> tuple[float, float] | None:
    """Proper crossing of segments ab and cd. Returns (t on ab, u on cd) or None.

    Touching at endpoints is ignored (that is OSM topology's job), so the
    parameters are kept strictly inside (eps, 1-eps).
    """
    lat = (a[0] + c[0]) / 2
    kx = m_per_deg_lon(lat)
    ax, ay = a[1] * kx, a[0] * M_PER_DEG_LAT
    bx, by = b[1] * kx, b[0] * M_PER_DEG_LAT
    cx, cy = c[1] * kx, c[0] * M_PER_DEG_LAT
    dx, dy = d[1] * kx, d[0] * M_PER_DEG_LAT
    rx, ry = bx - ax, by - ay
    sx, sy = dx - cx, dy - cy
    denom = rx * sy - ry * sx
    if abs(denom) < 1e-9:
        return None
    qx, qy = cx - ax, cy - ay
    t = (qx * sy - qy * sx) / denom
    u = (qx * ry - qy * rx) / denom
    eps = 1e-6
    if eps < t < 1 - eps and eps < u < 1 - eps:
        return t, u
    return None


class GridIndex:
    """Uniform grid over lat/lon for segment lookups. ~55 m cells by default."""

    def __init__(self, cell_deg: float = 0.0005):
        self.cell = cell_deg
        self.cells: dict[tuple[int, int], list] = {}

    def _key(self, lat: float, lon: float) -> tuple[int, int]:
        return int(math.floor(lat / self.cell)), int(math.floor(lon / self.cell))

    def insert(self, item, a, b) -> None:
        i0, j0 = self._key(min(a[0], b[0]), min(a[1], b[1]))
        i1, j1 = self._key(max(a[0], b[0]), max(a[1], b[1]))
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                self.cells.setdefault((i, j), []).append(item)

    def query(self, lat: float, lon: float, radius_m: float):
        r_lat = radius_m / M_PER_DEG_LAT
        r_lon = radius_m / m_per_deg_lon(lat)
        i0, j0 = self._key(lat - r_lat, lon - r_lon)
        i1, j1 = self._key(lat + r_lat, lon + r_lon)
        seen = set()
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                for item in self.cells.get((i, j), ()):
                    if id(item) not in seen:
                        seen.add(id(item))
                        yield item

    def query_segment(self, a, b):
        i0, j0 = self._key(min(a[0], b[0]), min(a[1], b[1]))
        i1, j1 = self._key(max(a[0], b[0]), max(a[1], b[1]))
        seen = set()
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                for item in self.cells.get((i, j), ()):
                    if id(item) not in seen:
                        seen.add(id(item))
                        yield item
