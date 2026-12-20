from unittest import mock

from django.test import SimpleTestCase

from routing.services.geocoding import GeocodingError, geocode


class GeocodingTests(SimpleTestCase):
    def test_city_state_resolved_offline(self):
        with mock.patch("routing.services.geocoding.requests.get") as http:
            place = geocode("Dallas, TX")
            http.assert_not_called()
        self.assertEqual(place.source, "offline_city_table")
        self.assertAlmostEqual(place.lat, 32.78, delta=0.3)

    def test_accepts_full_state_name_and_no_comma(self):
        self.assertEqual(geocode("Chicago, Illinois").source, "offline_city_table")
        self.assertEqual(geocode("Denver CO").source, "offline_city_table")
        self.assertEqual(geocode("Saint Louis, MO, USA").source, "offline_city_table")

    def test_coordinates(self):
        place = geocode("40.7128, -74.0060")
        self.assertEqual(place.source, "coordinates")

    def test_rejects_outside_usa(self):
        with self.assertRaises(GeocodingError):
            geocode("51.5074,-0.1278")  # London

    def test_rejects_empty(self):
        with self.assertRaises(GeocodingError):
            geocode("  ")

    def test_falls_back_to_nominatim_for_addresses(self):
        fake = mock.Mock()
        fake.json.return_value = [{"lat": "34.05", "lon": "-118.24", "display_name": "LA"}]
        fake.raise_for_status.return_value = None
        with mock.patch("routing.services.geocoding.requests.get", return_value=fake) as http:
            place = geocode("200 N Spring St, Los Angeles")
            http.assert_called_once()
        self.assertEqual(place.source, "nominatim")

    def test_rejects_canadian_city_without_network(self):
        with mock.patch("routing.services.geocoding.requests.get") as http:
            with self.assertRaises(GeocodingError):
                geocode("Toronto, ON")
            http.assert_not_called()
