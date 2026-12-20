# Fuel Route Optimizer API

A Django REST API that takes a **start** and **finish** location in the USA and returns:

- the driving **route** (GeoJSON) and an **interactive map**,
- the **cheapest fuel stops** along the way for a truck with a **500-mile range**,
- how many gallons to buy at each stop, and the **total fuel cost** at **10 MPG**,
- a **savings report** comparing the plan with what a typical driver would pay.

It makes **one call** to a free routing API per new trip (zero for a repeated trip), and answers in about **150 ms** (about **1 ms** from cache).

---

## Highlights

| | |
|---|---|
| **Proven-optimal fueling** | Uses the "fill-or-not-to-fill" algorithm, which is provably optimal on a fixed route. The tests check it against an exact dynamic programme on 3,000 random cases. |
| **Driver-friendly stops** | The pure optimum sometimes stops for just 1–2 gallons. Such top-ups are moved to a neighbouring stop. On New York → Los Angeles this cuts **13 stops to 9 for $0.99**. Set `min_gallons_per_stop: 0` to get the pure optimum. |
| **1 routing API call** | OSRM (free, no API key) returns the geometry, distance and duration in a single request. |
| **No geocoding calls for the 6,600 stations** | Stations are geocoded **offline** at import time from a US cities table. `"City, ST"` inputs are resolved offline too. |
| **Fast spatial search** | Stations are kept in memory in a KD-tree on the unit sphere. Finding every station near a 2,800-mile route takes milliseconds. |
| **Savings report** | Compares the plan with "drive until nearly empty, then fill up anywhere" and with the average price on the route. |
| **Caching** | Routes and results use a file-based cache that survives restarts. |
| **Robust** | If a stretch of road has no station within 10 miles, the search corridor widens automatically (25, then 50 miles). Inputs outside the USA are rejected cleanly. |
| **Quality** | 22 tests, OpenAPI/Swagger docs, Docker, Postman collection. |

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
| `min_gallons_per_stop` | no | 10 | 0 = pure mathematical optimum |
| `include_geometry` | no | true | Set false for a smaller response |

`GET /api/route/?start=...&finish=...` accepts the same parameters.

### Response (shortened)

```json
{
  "start":  {"resolved_name": "New York, NY", "lat": 40.748, "lng": -73.997, "geocoder": "offline_city_table"},
  "finish": {"resolved_name": "Los Angeles, CA", "lat": 33.973, "lng": -118.248, "geocoder": "offline_city_table"},
  "route":  {"distance_miles": 2790.3, "duration_hours": 41.2, "geometry": {"type": "LineString", "coordinates": [[-73.99, 40.74], "..."]}},
  "fuel_stops": [
    {"stop_number": 1, "name": "7-ELEVEN #40084", "city": "Palisades Park", "state": "NJ",
     "price_per_gallon": 3.099, "mile_marker": 0.0, "gallons_purchased": 42.59, "cost": 131.98,
     "fuel_on_arrival_gallons": 0.0, "distance_from_route_miles": 6.1, "lat": 40.84, "lng": -73.99}
  ],
  "summary": {"number_of_fuel_stops": 9, "total_gallons": 279.03, "total_fuel_cost": 855.12, "average_price_paid": 3.065},
  "savings_report": {
    "naive_strategy": {"cost": 965.40, "number_of_fuel_stops": 6},
    "saved_vs_naive": 110.28, "saved_vs_naive_percent": 11.4,
    "average_price_on_route": 3.56, "saved_vs_average_price": 138.5,
    "mathematical_optimum": {"cost": 854.13, "number_of_fuel_stops": 13, "extra_cost_for_fewer_stops": 0.99}
  },
  "map_url": "http://127.0.0.1:8000/api/route/map/?start=New+York%2C+NY&finish=Los+Angeles%2C+CA",
  "meta": {"routing_api_calls": 1, "candidate_stations_on_route": 349, "cached": false, "compute_ms": 412.0}
}
```

*(Figures are illustrative; real values depend on the live route.)*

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

- The tank starts empty. The first fill-up is at the station nearest the start, so **every gallon burned is paid for** and the total is the true cost of the trip.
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
