"""Orchestrates one trip: geocode -> 1 routing call -> stations -> optimise."""

import hashlib
import json
import time

import numpy as np
from django.conf import settings
from django.core.cache import cache

from . import routing_client
from .geo import cumulative_miles, densify, downsample
from .geocoding import geocode
from .optimizer import InfeasibleRouteError, Stop, consolidate, naive_plan, optimal_plan
from .station_index import get_index

RESULT_CACHE_VERSION = "plan:v4"


def _result_key(start, finish, mpg, max_range, corridor, min_gallons):
    raw = json.dumps([start.lower(), finish.lower(), mpg, max_range, corridor, min_gallons])
    return f"{RESULT_CACHE_VERSION}:{hashlib.sha1(raw.encode()).hexdigest()}"


def plan_trip(start: str, finish: str, mpg=None, max_range=None, corridor=None,
              min_gallons=None):
    """Return the full JSON-serialisable result for a trip."""
    t0 = time.perf_counter()
    cfg = settings.FUEL_OPTIMIZER
    mpg = float(mpg or cfg["MPG"])
    max_range = float(max_range or cfg["MAX_RANGE_MILES"])
    corridor = float(corridor or cfg["CORRIDOR_MILES"])
    min_gallons = float(cfg["MIN_GALLONS_PER_STOP"] if min_gallons is None else min_gallons)

    key = _result_key(start, finish, mpg, max_range, corridor, min_gallons)
    cached = cache.get(key)
    if cached is not None:
        cached["meta"].update(
            cached=True,
            routing_api_calls=0,
            compute_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
        return cached

    origin = geocode(start)
    destination = geocode(finish)

    route = routing_client.get_route((origin.lat, origin.lng), (destination.lat, destination.lng))
    routing_calls = 0 if route.from_cache else 1

    dense = densify(route.coords, max_step_miles=0.5)
    cum = cumulative_miles(dense)
    # Scale our geometric miles to OSRM's road distance so mile markers match.
    scale = route.distance_miles / cum[-1] if cum[-1] > 0 else 1.0
    cum = cum * scale
    total = route.distance_miles

    index = get_index()
    # The truck starts empty, so the first fill-up is billed at mile 0. Which
    # station prices it:
    #   1) the station ON the route, within the first ORIGIN_ROUTE_WINDOW_MILES,
    #      that is closest (straight line) to the start point;
    #   2) otherwise the station closest to the start anywhere.
    # Only when no station exists within ORIGIN_MAX_DISTANCE_MILES of the start
    # is the trip rejected (e.g. Houston has no station in the price sheet; the
    # nearest is ~53 miles away, which is fine).
    window = float(cfg["ORIGIN_ROUTE_WINDOW_MILES"])
    max_origin = float(cfg["ORIGIN_MAX_DISTANCE_MILES"])
    nearest_row = index.nearest(origin.lat, origin.lng)
    nearest_gap = float(_dist_miles(origin.lat, origin.lng,
                                    index.lat[nearest_row], index.lng[nearest_row]))
    if nearest_gap > max_origin:
        raise InfeasibleRouteError(
            0.0, nearest_gap,
            message=(f"No fuel station within {max_origin:.0f} miles of the start "
                     f"(nearest is {nearest_gap:.0f} miles away)."),
        )

    corridors = [corridor] + [c for c in cfg["CORRIDOR_FALLBACKS_MILES"] if c > corridor]
    last_error = None
    for used_corridor in corridors:
        on_route = index.along_route(dense, cum, used_corridor)
        early = [c for c in on_route if c.mile <= window]
        if early:
            gaps = [float(_dist_miles(origin.lat, origin.lng, index.lat[c.row], index.lng[c.row]))
                    for c in early]
            origin_row = early[int(np.argmin(gaps))].row
        else:
            origin_row = nearest_row
        candidates = [c for c in on_route if c.row != origin_row]
        stops = [Stop(0.0, float(index.prices[origin_row]), ("origin", origin_row, None))]
        stops += [Stop(c.mile, float(index.prices[c.row]), ("route", c.row, c.off_route_miles))
                  for c in candidates]
        try:
            exact = optimal_plan(stops, total, max_range, mpg)
            best = consolidate(exact, max_range / mpg, min_gallons)
            baseline = naive_plan(stops, total, max_range, mpg)
            break
        except InfeasibleRouteError as exc:
            last_error = exc
    else:
        raise last_error

    result = _build_response(
        origin, destination, route, dense, total, best, baseline, stops, index,
        origin_row, mpg, max_range, used_corridor,
    )
    result["savings_report"]["mathematical_optimum"] = {
        "description": "Cheapest possible plan if the driver accepted very small top-ups.",
        "cost": _money(exact.total_cost),
        "number_of_fuel_stops": len(exact.purchases),
        "extra_cost_for_fewer_stops": _money(best.total_cost - exact.total_cost),
        "min_gallons_per_stop": min_gallons,
    }
    result["meta"] = {
        "routing_api_calls": routing_calls,
        "routing_provider": "OSRM (router.project-osrm.org)",
        "candidate_stations_on_route": len(stops),
        "corridor_miles_used": used_corridor,
        "cached": False,
        "compute_ms": round((time.perf_counter() - t0) * 1000, 1),
    }
    cache.set(key, result)
    return result


def _money(x):
    return round(float(x), 2)


def _build_response(origin, destination, route, dense, total, best, baseline, stops,
                    index, origin_row, mpg, max_range, corridor):
    origin_dist = float(np.round(
        _dist_miles(origin.lat, origin.lng, index.lat[origin_row], index.lng[origin_row]), 2))

    fuel_stops = []
    for n, p in enumerate(best.purchases, start=1):
        kind, row, off = p.stop.ref
        s = index.station_dict(row)
        s.update(
            stop_number=n,
            mile_marker=round(p.stop.mile, 1),
            distance_from_route_miles=round(origin_dist if kind == "origin" else off, 2),
            is_origin_fill_up=kind == "origin",
            fuel_on_arrival_gallons=round(p.fuel_on_arrival, 2),
            gallons_purchased=round(p.gallons, 2),
            cost=_money(p.cost),
        )
        fuel_stops.append(s)

    total_gallons = best.total_gallons
    route_prices = np.array([s.price for s in stops])
    avg_price = float(route_prices.mean())
    naive_cost = baseline.total_cost
    avg_cost = total_gallons * avg_price

    geometry = downsample(dense, 1500)
    return {
        "start": origin.as_dict(),
        "finish": destination.as_dict(),
        "vehicle": {
            "max_range_miles": max_range,
            "miles_per_gallon": mpg,
            "tank_capacity_gallons": round(max_range / mpg, 2),
            "assumption": "Tank starts empty; first fill-up is at the station nearest the start.",
        },
        "route": {
            "distance_miles": round(total, 1),
            "duration_hours": round(route.duration_hours, 2),
            "geometry": {
                "type": "LineString",
                "coordinates": [[round(lng, 5), round(lat, 5)] for lat, lng in geometry],
            },
        },
        "fuel_stops": fuel_stops,
        "summary": {
            "number_of_fuel_stops": len(fuel_stops),
            "total_gallons": round(total_gallons, 2),
            "total_fuel_cost": _money(best.total_cost),
            "average_price_paid": round(best.total_cost / total_gallons, 3) if total_gallons else 0,
        },
        "savings_report": {
            "optimized_cost": _money(best.total_cost),
            "naive_strategy": {
                "description": "Drive until nearly empty, then fill up at whatever station is there.",
                "cost": _money(naive_cost),
                "number_of_fuel_stops": len(baseline.purchases),
            },
            "saved_vs_naive": _money(naive_cost - best.total_cost),
            "saved_vs_naive_percent": round(100 * (naive_cost - best.total_cost) / naive_cost, 1)
            if naive_cost else 0,
            "average_price_on_route": round(avg_price, 3),
            "cost_at_average_price": _money(avg_cost),
            "saved_vs_average_price": _money(avg_cost - best.total_cost),
        },
    }


def _dist_miles(lat1, lng1, lat2, lng2):
    from .geo import haversine_miles

    return haversine_miles(lat1, lng1, lat2, lng2)
