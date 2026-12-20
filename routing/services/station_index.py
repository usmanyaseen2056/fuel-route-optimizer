"""In-memory spatial index of all fuel stations.

Stations are loaded from the database once per process into numpy arrays and
a KD-tree. Finding every station near a 2,800-mile route then takes a few
milliseconds instead of scanning thousands of rows per request.
"""

import threading
from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from .geo import chord_to_miles, miles_to_chord, to_unit_xyz

_lock = threading.Lock()
_index = None


@dataclass
class Candidate:
    """A station projected onto the route."""

    row: int                # index into StationIndex arrays
    mile: float             # distance from route start, along the route
    off_route_miles: float  # straight-line distance from the route


class StationIndex:
    def __init__(self, records):
        self.ids = np.array([r["opis_id"] for r in records], dtype=int)
        self.names = [r["name"] for r in records]
        self.addresses = [r["address"] for r in records]
        self.cities = [r["city"] for r in records]
        self.states = [r["state"] for r in records]
        self.prices = np.array([float(r["price"]) for r in records], dtype=float)
        self.lat = np.array([r["latitude"] for r in records], dtype=float)
        self.lng = np.array([r["longitude"] for r in records], dtype=float)
        self.xyz = to_unit_xyz(self.lat, self.lng) if records else np.zeros((0, 3))
        self.tree = cKDTree(self.xyz) if records else None

    def __len__(self):
        return len(self.ids)

    def nearest(self, lat, lng):
        """Row of the station closest to a point (used for the origin price)."""
        if self.tree is None:
            return None
        _, row = self.tree.query(to_unit_xyz([lat], [lng])[0])
        return int(row)

    def along_route(self, route_coords, cum_miles, corridor_miles):
        """All stations within `corridor_miles` of the route, sorted by mile."""
        if self.tree is None:
            return []
        route_xyz = to_unit_xyz(route_coords[:, 0], route_coords[:, 1])
        route_tree = cKDTree(route_xyz)
        radius = miles_to_chord(corridor_miles)

        # 1) cheap pre-filter: stations near ANY route point (ball query on the
        #    station tree with the route tree — one vectorised call)
        hits = route_tree.query_ball_tree(self.tree, r=radius)
        rows = np.unique(np.fromiter((j for lst in hits for j in lst), dtype=int))
        if rows.size == 0:
            return []

        # 2) exact projection: nearest route point for each nearby station
        dist, idx = route_tree.query(self.xyz[rows])
        off = chord_to_miles(dist)
        miles = cum_miles[idx]
        order = np.lexsort((self.prices[rows], miles))
        return [Candidate(int(rows[k]), float(miles[k]), float(off[k])) for k in order]

    def station_dict(self, row):
        return {
            "station_id": int(self.ids[row]),
            "name": self.names[row],
            "address": self.addresses[row],
            "city": self.cities[row],
            "state": self.states[row],
            "lat": round(float(self.lat[row]), 6),
            "lng": round(float(self.lng[row]), 6),
            "price_per_gallon": round(float(self.prices[row]), 3),
        }


def get_index() -> StationIndex:
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                from routing.models import FuelStation

                records = list(FuelStation.objects.values(
                    "opis_id", "name", "address", "city", "state", "price",
                    "latitude", "longitude"))
                _index = StationIndex(records)
    return _index


def reset_index():
    global _index
    with _lock:
        _index = None
