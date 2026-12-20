"""The one and only call to the external routing API (OSRM, free, no key)."""

import logging
from dataclasses import dataclass

import numpy as np
import requests
from django.conf import settings
from django.core.cache import cache

from .geo import METERS_PER_MILE

logger = logging.getLogger(__name__)


class RoutingError(RuntimeError):
    pass


class NoRouteError(RoutingError):
    """The service answered, but no road connects the two points."""


@dataclass
class Route:
    coords: np.ndarray  # (N, 2) [lat, lng]
    distance_miles: float
    duration_hours: float
    from_cache: bool = False


def _cache_key(start, finish):
    return "osrm:v1:%.5f,%.5f;%.5f,%.5f" % (start[0], start[1], finish[0], finish[1])


def get_route(start: tuple, finish: tuple) -> Route:
    """Fetch the driving route between two (lat, lng) points.

    One HTTP request returns the full geometry plus distance and duration.
    Results are cached, so a repeated trip makes zero external calls.
    """
    key = _cache_key(start, finish)
    cached = cache.get(key)
    if cached is not None:
        return Route(np.asarray(cached["coords"]), cached["distance_miles"],
                     cached["duration_hours"], from_cache=True)

    cfg = settings.FUEL_OPTIMIZER
    url = (
        f"{cfg['OSRM_BASE_URL'].rstrip('/')}/route/v1/driving/"
        f"{start[1]},{start[0]};{finish[1]},{finish[0]}"
    )
    params = {"overview": "full", "geometries": "geojson", "steps": "false"}
    logger.info("Routing API call: %s", url)
    try:
        resp = requests.get(url, params=params, timeout=cfg["HTTP_TIMEOUT_SECONDS"],
                            headers={"User-Agent": cfg["USER_AGENT"]})
        # OSRM answers "no road between these points" with HTTP 400.
        if resp.status_code == 400 and resp.json().get("code") in ("NoRoute", "NoSegment"):
            raise NoRouteError("No drivable route between these two locations.")
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as exc:
        raise RoutingError(f"Routing service unavailable: {exc}") from exc

    if data.get("code") != "Ok" or not data.get("routes"):
        raise RoutingError(f"No drivable route found ({data.get('code')}).")

    r = data["routes"][0]
    coords = np.asarray(r["geometry"]["coordinates"], dtype=float)[:, ::-1]  # -> lat,lng
    route = Route(coords, r["distance"] / METERS_PER_MILE, r["duration"] / 3600.0)
    cache.set(key, {"coords": coords.tolist(), "distance_miles": route.distance_miles,
                    "duration_hours": route.duration_hours})
    return route
