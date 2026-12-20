# Fuel Route Optimizer API

A Django REST API that takes a **start** and **finish** location in the USA and returns:

- the driving **route** (GeoJSON) and an **interactive map**,
- the **cheapest fuel stops** along the way for a truck with a **500-mile range**,
- how many gallons to buy at each stop, and the **total fuel cost** at **10 MPG**,
- a **savings report** comparing the plan with what a typical driver would pay.

It makes **one call** to a free routing API per new trip (zero for a repeated trip). Its own processing takes about **30 ms** for a cross-country trip; the rest of a first request is the routing API's network time. A repeated trip is answered from cache in about **15 ms**.

---

## Highlights

| | |
|---|---|
| **Proven-optimal fueling** | Uses the "fill-or-not-to-fill" algorithm, which is provably optimal on a fixed route. The tests check it against an exact dynamic programme on 3,000 random cases. |
| **Driver-friendly stops** | The pure optimum sometimes stops for just 1–2 gallons. Such top-ups are moved to a neighbouring stop. On New York → Los Angeles this cuts **20 stops to 9 for $3.97**. Set `min_gallons_per_stop: 0` to get the pure optimum. |
| **1 routing API call** | OSRM (free, no API key) returns the geometry, distance and duration in a single request. |
| **No geocoding calls for the 6,600 stations** | Stations are geocoded **offline** at import time from a US cities table. `"City, ST"` inputs are resolved offline too. |
| **Fast spatial search** | Stations are kept in memory in a KD-tree on the unit sphere. Finding every station near a 2,800-mile route takes milliseconds. |
| **Savings report** | Compares the plan with "drive until nearly empty, then fill up anywhere" and with the average price on the route. |
| **Caching** | Routes and results use a file-based cache that survives restarts. |
| **Robust** | If a stretch of road has no station within 10 miles, the search corridor widens automatically (25, then 50 miles). Inputs outside the USA are rejected cleanly. |
| **Quality** | 27 tests, OpenAPI/Swagger docs, Docker, Postman collection. |

---

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python manage.py migrate
python manage.py import_stations     # loads ~6,600 US stations, takes about 1 second
python manage.py runserver
```

Open:

- Map: <http://127.0.0.1:8000/api/route/map/?start=New%20York,%20NY&finish=Los%20Angeles,%20CA>
- API docs (Swagger): <http://127.0.0.1:8000/api/docs/>

Or with Docker:

```bash
docker build -t fuel-route-optimizer .
docker run -p 8000:8000 fuel-route-optimizer
```

Run the tests:

```bash
python manage.py test routing
```

---

## API

### `POST /api/route/`

```json
{
  "start": "New York, NY",
  "finish": "Los Angeles, CA"
}
```

| Field | Required | Default | Notes |
|---|---|---|---|
| `start`, `finish` | yes | | `"City, ST"`, `"City, State"`, `"lat,lng"` or a full address |
| `mpg` | no | 10 | |
| `max_range_miles` | no | 500 | |
| `corridor_miles` | no | 10 | Max distance of a station from the route |
| `min_gallons_per_stop` | no | 20 | 0 = pure mathematical optimum |
| `include_geometry` | no | true | Set false for a smaller response |

`GET /api/route/?start=...&finish=...` accepts the same parameters.

### Real results

Measured with the supplied price sheet and live OSRM routes. "Typical driver" means driving until nearly empty, then filling up at whatever station is there.

| Trip | Miles | Fuel stops | Optimized cost | Typical driver | Saved |
|---|---:|---:|---:|---:|---:|
| New York, NY → Los Angeles, CA | 2,801 | 9 | $853.35 | $924.92 | **$71.57 (7.7%)** |
| Seattle, WA → Miami, FL | 3,324 | 10 | $1,018.36 | $1,174.34 | **$155.97 (13.3%)** |
| Dallas, TX → Chicago, IL | 914 | 4 | $262.22 | $278.45 | **$16.23 (5.8%)** |
| Houston, TX → Austin, TX | 178 | 1 | $55.77 | $55.77 | $0 (one tank, no choice) |

Processing time (route already fetched): 7–32 ms. First request: about 0.3–1.5 s, almost all of it the routing API's network time.

### Response (shortened, New York → Los Angeles)

```json
{
  "start":  {"resolved_name": "New York, NY", "lat": 40.74838, "lng": -73.996705, "geocoder": "offline_city_table"},
  "finish": {"resolved_name": "Los Angeles, CA", "lat": 33.973093, "lng": -118.247896, "geocoder": "offline_city_table"},
  "route":  {"distance_miles": 2800.6, "duration_hours": 49.83, "geometry": {"type": "LineString", "coordinates": ["..."]}},
  "fuel_stops": [
    {"stop_number": 2, "name": "ACI TRUCK STOP", "city": "Columbia", "state": "NJ",
     "price_per_gallon": 3.079, "mile_marker": 65.0, "gallons_purchased": 49.11, "cost": 151.21},
    {"stop_number": 5, "name": "AKAL TRAVEL CENTER", "city": "Waco", "state": "NE",
     "price_per_gallon": 2.799, "mile_marker": 1335.7, "gallons_purchased": 50.0, "cost": 139.95}
  ],
  "summary": {"number_of_fuel_stops": 9, "total_gallons": 280.06, "total_fuel_cost": 853.35},
  "savings_report": {
    "naive_strategy": {"cost": 924.92, "number_of_fuel_stops": 6},
    "saved_vs_naive": 71.57, "saved_vs_naive_percent": 7.7,
    "saved_vs_average_price": 123.72,
    "mathematical_optimum": {"cost": 849.39, "number_of_fuel_stops": 20, "extra_cost_for_fewer_stops": 3.97}
  },
  "map_url": "http://127.0.0.1:8000/api/route/map/?start=New+York%2C+NY&finish=Los+Angeles%2C+CA",
  "meta": {"routing_api_calls": 1, "candidate_stations_on_route": 449, "cached": false}
}
```

Errors: `400` invalid input or outside the USA, `422` no station within range on part of the route, `502` routing service unavailable.

Other endpoints: `GET /api/route/map/` (HTML map), `GET /api/health/`, `GET /api/docs/`.

---

## How it works

```
start, finish
   │  geocode (offline "City, ST" table → lat/lng; Nominatim only for full street addresses)
   ▼
OSRM  ── 1 HTTP call ──►  route geometry + distance + duration      (cached)
   │
   ▼  densify the line to ≤ 0.5-mile steps, compute mile markers
KD-tree of 6,600 stations  ──►  stations within 10 mi of the route, with mile marker
   │
   ▼
optimal_plan()   proven-optimal greedy ("fill or not to fill")
consolidate()    move tiny top-ups to a neighbouring stop (driver-friendly)
naive_plan()     baseline for the savings report
   │
   ▼
JSON response + Leaflet map
```

### The fueling algorithm

At each station *i* on the route:

1. If a **cheaper** station (or the destination) is within reach on a full tank, buy **only enough** to get to the first such station.
2. Otherwise this is the cheapest fuel in range, so **fill the tank** and drive to the cheapest station within range.

On a fixed route with linear prices this is optimal. See Khuller, Malekian & Mestre, *To Fill or Not to Fill: The Gas Station Problem* (2007). It runs in O(n·k), where k is the number of stations within one tank range. In practice that is under 1 ms.

### Assumptions

- The tank starts empty and the first fill-up is billed at mile 0, so **every gallon burned is paid for** and the total is the true cost of the trip. That fill-up is priced at the station **on the route, within the first 100 route-miles, closest to the start**. If there is none, the station closest to the start is used. Its distance is reported as `distance_from_route_miles`. A trip is rejected (422) only if no station lies within 150 miles of the start. For example, the price sheet has no station in Houston, so Houston → Austin uses Liberty, TX, 53 miles away.
- A station's location is the centre of its city (the price sheet has no coordinates). That is why the default corridor is 10 miles.
- Duplicate OPIS IDs in the sheet are merged, keeping the lowest price. Canadian rows are skipped.
- Detours to reach a station are not added to the fuel used. `distance_from_route_miles` is reported for each stop.

---

## Project layout

```
config/                     Django settings and URLs
routing/
  models.py                 FuelStation
  management/commands/
    import_stations.py      CSV → DB with offline geocoding, dedupe, non-US filter
  services/
    geocoding.py            "City, ST" / "lat,lng" offline; Nominatim fallback
    routing_client.py       the single OSRM call (cached)
    station_index.py        in-memory KD-tree, stations along a route
    optimizer.py            optimal_plan, consolidate, naive_plan
    planner.py              orchestration + response + result cache
    geo.py                  vectorised haversine, densify, unit-sphere helpers
  views.py, serializers.py, urls.py
  templates/routing/map.html  Leaflet map
  tests/                    optimizer (vs exact DP), geocoding, API (routing mocked)
data/
  fuel_prices.csv           price sheet supplied with the assessment
  us_cities.csv             US cities with coordinates (kelvins/US-Cities-Database, MIT)
postman_collection.json     ready-made requests for Postman
```

## Configuration

Settings live in `config/settings.py` under `FUEL_OPTIMIZER`. You can also set environment variables:

- `OSRM_BASE_URL`: point at a self-hosted OSRM for production volumes. The public demo server is rate-limited.
- `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`.
