"""Small geodesy helpers. All coordinates at the API boundary are WGS84 (EPSG:4326)."""
from __future__ import annotations

import math
from dataclasses import dataclass

EARTH_RADIUS_M = 6_371_008.8


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


@dataclass(frozen=True)
class BBox:
    south: float
    west: float
    north: float
    east: float

    def contains(self, lat: float, lon: float, margin_deg: float = 0.0) -> bool:
        return (
            self.south - margin_deg <= lat <= self.north + margin_deg
            and self.west - margin_deg <= lon <= self.east + margin_deg
        )

    def as_list(self) -> list[float]:
        return [self.south, self.west, self.north, self.east]

    @property
    def center(self) -> tuple[float, float]:
        return ((self.south + self.north) / 2, (self.west + self.east) / 2)


# Inner Hanoi study area. Covers Hoan Kiem, Ba Dinh, Dong Da, Hai Ba Trung,
# Tay Ho (southern part), Cau Giay and Thanh Xuan. Adjust in one place if the
# team agrees on a different footprint with Core A (the prediction grid must
# cover at least this box).
INNER_HANOI = BBox(south=20.975, west=105.770, north=21.085, east=105.880)


class LocalProjection:
    """Equirectangular projection around a reference latitude.

    Good to well under 0.5% over a ~15 km city box, which is all we need for
    nearest-node lookups and A* heuristics. Never used for reported lengths.
    """

    def __init__(self, lat0: float, lon0: float):
        self.lat0 = lat0
        self.lon0 = lon0
        self.kx = math.cos(math.radians(lat0)) * math.pi * EARTH_RADIUS_M / 180.0
        self.ky = math.pi * EARTH_RADIUS_M / 180.0

    def xy(self, lat, lon):
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky
