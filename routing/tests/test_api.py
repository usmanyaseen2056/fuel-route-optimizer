"""End-to-end API tests. The routing API is mocked so tests run offline."""

from unittest import mock

import numpy as np
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from routing.services.geo import cumulative_miles, densify
from routing.services.routing_client import Route
from routing.services.station_index import reset_index

# A rough I-80 / I-76 style polyline New York -> Chicago -> Denver -> LA.
WAYPOINTS = np.array([
    [40.71, -74.01], [40.27, -76.88], [40.44, -79.99], [41.08, -81.52],
    [41.88, -87.63], [41.59, -93.62], [41.26, -95.94], [40.81, -96.70],
    [39.74, -104.99], [39.06, -108.55], [38.57, -109.55], [37.10, -113.58],
    [36.17, -115.14], [34.90, -117.02], [34.05, -118.24],
])


def fake_route(start, finish):
    coords = densify(WAYPOINTS, 5.0)
    return Route(coords, float(cumulative_miles(coords)[-1]), 41.0)


TEST_CACHE = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


@override_settings(CACHES=TEST_CACHE)
class RouteApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("import_stations", verbosity=0, stdout=open("/dev/null", "w"))

    def setUp(self):
        cache.clear()
        reset_index()
        self.client = APIClient()
        patcher = mock.patch("routing.services.routing_client.requests.get")
        self.http = patcher.start()
        self.addCleanup(patcher.stop)
        resp = mock.Mock()
        coords = densify(WAYPOINTS, 5.0)
        resp.json.return_value = {
            "code": "Ok",
            "routes": [{
                "distance": float(cumulative_miles(coords)[-1]) * 1609.344,
                "duration": 41 * 3600,
                "geometry": {"type": "LineString", "coordinates": coords[:, ::-1].tolist()},
            }],
        }
        resp.raise_for_status.return_value = None
        self.http.return_value = resp

    def post(self, **body):
        return self.client.post("/api/route/", body, format="json")

    def test_cross_country_plan(self):
        r = self.post(start="New York, NY", finish="Los Angeles, CA")
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        self.assertEqual(self.http.call_count, 1)               # exactly ONE routing call
        self.assertEqual(data["meta"]["routing_api_calls"], 1)
        self.assertGreaterEqual(len(data["fuel_stops"]), 6)     # ~2,800 mi / 500 mi range
        total_miles = data["route"]["distance_miles"]
        self.assertAlmostEqual(data["summary"]["total_gallons"], total_miles / 10, delta=0.2)
        self.assertGreater(data["summary"]["total_fuel_cost"], 0)
        self.assertGreaterEqual(data["savings_report"]["saved_vs_naive"], 0)
        self.assertIn("map_url", data)

        # no leg between stops is longer than the range
        miles = [s["mile_marker"] for s in data["fuel_stops"]] + [total_miles]
        self.assertTrue(all(b - a <= 500.5 for a, b in zip(miles, miles[1:])))

    def test_repeated_request_is_cached_with_zero_routing_calls(self):
        self.post(start="New York, NY", finish="Los Angeles, CA")
        r = self.post(start="New York, NY", finish="Los Angeles, CA")
        self.assertEqual(self.http.call_count, 1)
        self.assertTrue(r.json()["meta"]["cached"])
        self.assertEqual(r.json()["meta"]["routing_api_calls"], 0)

    def test_get_and_map_page(self):
        r = self.client.get("/api/route/", {"start": "New York, NY", "finish": "Los Angeles, CA",
                                            "include_geometry": "false"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("geometry", r.json()["route"])
        page = self.client.get("/api/route/map/", {"start": "New York, NY", "finish": "Los Angeles, CA"})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "leaflet")

    def test_validation_errors(self):
        self.assertEqual(self.post(start="New York, NY").status_code, 400)
        r = self.post(start="51.5,-0.12", finish="Los Angeles, CA")
        self.assertEqual(r.status_code, 400)
        self.assertIn("USA", r.json()["error"])

    def test_health(self):
        r = self.client.get("/api/health/")
        self.assertGreater(r.json()["stations_loaded"], 6000)

    def test_map_page_with_bad_input_is_400_not_500(self):
        for params in ({}, {"start": "Boston, MA"},
                       {"start": "Boston, MA", "finish": "Miami, FL", "mpg": "abc"}):
            r = self.client.get("/api/route/map/", params)
            self.assertEqual(r.status_code, 400, params)
            self.assertContains(r, "Could not plan this route", status_code=400)

    def test_no_road_between_points_is_400(self):
        self.http.return_value = mock.Mock(status_code=400)
        self.http.return_value.json.return_value = {"code": "NoRoute"}
        r = self.post(start="Seattle, WA", finish="Honolulu, HI")
        self.assertEqual(r.status_code, 400)
        self.assertIn("No drivable route", r.json()["error"])

    def test_start_far_from_any_station_is_422(self):
        r = self.post(start="Anchorage, AK", finish="Fairbanks, AK")
        self.assertEqual(r.status_code, 422)
        self.assertIn("of the start", r.json()["error"])

    def test_import_clears_cached_plans(self):
        cache.set("stale", 1)
        call_command("import_stations", stdout=open("/dev/null", "w"))
        self.assertIsNone(cache.get("stale"))

    def test_houston_to_austin_regression(self):
        """Houston has no station in the price sheet (nearest ~53 mi away).
        This used to return 422; it must plan the trip and report the
        distance of the origin fill-up station."""
        coords = densify(np.array([[29.596, -95.459], [29.75, -95.90], [29.95, -96.60],
                                   [30.18, -97.40], [30.211, -97.943]]), 2.0)
        resp = mock.Mock(status_code=200)
        resp.raise_for_status.return_value = None
        resp.json.return_value = {"code": "Ok", "routes": [{
            "distance": float(cumulative_miles(coords)[-1]) * 1609.344,
            "duration": 3 * 3600,
            "geometry": {"type": "LineString", "coordinates": coords[:, ::-1].tolist()},
        }]}
        self.http.return_value = resp

        r = self.post(start="Houston, TX", finish="Austin, TX")
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        first = data["fuel_stops"][0]
        self.assertTrue(first["is_origin_fill_up"])
        self.assertEqual(first["mile_marker"], 0.0)
        self.assertGreater(first["distance_from_route_miles"], 0)
        self.assertLessEqual(first["distance_from_route_miles"], 150)
        self.assertAlmostEqual(data["summary"]["total_gallons"],
                               data["route"]["distance_miles"] / 10, delta=0.1)
