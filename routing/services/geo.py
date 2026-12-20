"""Small, vectorised geometry helpers (no GIS stack required)."""

import numpy as np

EARTH_RADIUS_MILES = 3958.7613
METERS_PER_MILE = 1609.344

# Rough bounding box of the 50 states (incl. Alaska and Hawaii).
USA_BOUNDS = {"min_lat": 18.0, "max_lat": 72.0, "min_lng": -180.0, "max_lng": -66.0}


def is_in_usa(lat: float, lng: float) -> bool:
    b = USA_BOUNDS
    return b["min_lat"] <= lat <= b["max_lat"] and b["min_lng"] <= lng <= b["max_lng"]


def to_unit_xyz(lat, lng):
    """Convert degrees to 3-D unit vectors, so a KD-tree can index the sphere."""
    lat_r = np.radians(np.asarray(lat, dtype=float))
    lng_r = np.radians(np.asarray(lng, dtype=float))
    cos_lat = np.cos(lat_r)
    return np.column_stack(
        (cos_lat * np.cos(lng_r), cos_lat * np.sin(lng_r), np.sin(lat_r))
    )


def miles_to_chord(miles: float) -> float:
    """Great-circle miles -> straight-line distance between unit vectors."""
    return 2.0 * np.sin(miles / (2.0 * EARTH_RADIUS_MILES))


def chord_to_miles(chord):
    return 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.clip(chord / 2.0, 0.0, 1.0))


def haversine_miles(lat1, lng1, lat2, lng2):
    lat1, lng1, lat2, lng2 = map(np.radians, (lat1, lng1, lat2, lng2))
    a = (
        np.sin((lat2 - lat1) / 2) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin((lng2 - lng1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))


def densify(coords: np.ndarray, max_step_miles: float = 0.5) -> np.ndarray:
    """Insert points so no two consecutive route points are > max_step apart.

    `coords` is an (N, 2) array of [lat, lng]. Long straight highway segments
    have very few vertices; densifying makes "nearest point on route" accurate.
    """
    if len(coords) < 2:
        return coords
    seg = haversine_miles(coords[:-1, 0], coords[:-1, 1], coords[1:, 0], coords[1:, 1])
    parts = np.maximum(1, np.ceil(seg / max_step_miles).astype(int))
    # Fully vectorised: segment index and fraction for every output point.
    seg_idx = np.repeat(np.arange(len(parts)), parts)
    starts = np.repeat(np.cumsum(parts) - parts, parts)
    frac = (np.arange(seg_idx.size) - starts) / parts[seg_idx]
    a, b = coords[seg_idx], coords[seg_idx + 1]
    return np.vstack((a + (b - a) * frac[:, None], coords[-1:]))


def cumulative_miles(coords: np.ndarray) -> np.ndarray:
    seg = haversine_miles(coords[:-1, 0], coords[:-1, 1], coords[1:, 0], coords[1:, 1])
    return np.concatenate(([0.0], np.cumsum(seg)))


def downsample(coords: np.ndarray, max_points: int = 1500) -> np.ndarray:
    """Thin a polyline for the JSON response / map, keeping both end points."""
    if len(coords) <= max_points:
        return coords
    idx = np.linspace(0, len(coords) - 1, max_points).round().astype(int)
    return coords[np.unique(idx)]
