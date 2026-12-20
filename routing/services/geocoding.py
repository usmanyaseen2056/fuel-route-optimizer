"""Turn user input into coordinates, offline whenever possible.

Resolution order (first match wins):
1. "lat,lng"            e.g. "40.7128,-74.0060"           -> no network
2. "City, ST"           e.g. "Dallas, TX" / "Dallas TX"   -> offline US cities table
3. anything else        e.g. "1600 Amphitheatre Pkwy ..." -> Nominatim (free), 1 call
"""

import csv
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import requests
from django.conf import settings

from .geo import is_in_usa

CITIES_CSV = Path(settings.BASE_DIR) / "data" / "us_cities.csv"

US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID",
    "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO",
    "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA",
    "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
}

STATE_NAMES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR",
    "CALIFORNIA": "CA", "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE",
    "DISTRICT OF COLUMBIA": "DC", "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI",
    "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS",
    "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD",
    "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS",
    "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK",
    "OREGON": "OR", "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI",
    "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX",
    "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA",
    "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
}

CANADIAN_PROVINCES = {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}

_LATLNG_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


class GeocodingError(ValueError):
    """Raised when an input cannot be resolved to a point inside the USA."""


@dataclass(frozen=True)
class Place:
    query: str
    name: str
    lat: float
    lng: float
    source: str  # "coordinates" | "offline_city_table" | "nominatim"

    def as_dict(self):
        return {
            "query": self.query,
            "resolved_name": self.name,
            "lat": round(self.lat, 6),
            "lng": round(self.lng, 6),
            "geocoder": self.source,
        }


def normalize_city(name: str) -> str:
    """Uppercase, strip accents/punctuation, unify SAINT/ST, FORT/FT, MOUNT/MT."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().upper()
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    s = re.sub(r"\bSAINT\b", "ST", s)
    s = re.sub(r"\bFORT\b", "FT", s)
    s = re.sub(r"\bMOUNT\b", "MT", s)
    return " ".join(s.split())


@lru_cache(maxsize=1)
def city_table() -> dict:
    """{(NORMALIZED CITY, ST): (lat, lng, display name)} loaded once per process."""
    table = {}
    with open(CITIES_CSV, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            key = (normalize_city(row["CITY"]), row["STATE_CODE"].strip())
            table.setdefault(
                key,
                (float(row["LATITUDE"]), float(row["LONGITUDE"]),
                 f"{row['CITY']}, {row['STATE_CODE']}"),
            )
    return table


def lookup_city(city: str, state: str):
    return city_table().get((normalize_city(city), state.strip().upper()))


def _split_city_state(text: str):
    """'Dallas, TX' / 'Dallas TX' / 'Dallas, Texas' / 'Dallas, TX, USA' -> (city, ST)."""
    t = re.sub(r",?\s*(USA|US|UNITED STATES( OF AMERICA)?)\s*$", "", text.strip(), flags=re.I)
    t = re.sub(r"\s+\d{5}(-\d{4})?$", "", t)  # drop a trailing ZIP code
    if "," in t:
        city, state = t.rsplit(",", 1)
    else:
        parts = t.rsplit(" ", 1)
        if len(parts) != 2:
            return None
        city, state = parts
    state = state.strip().upper()
    state = STATE_NAMES.get(state, state)
    if state not in US_STATES or not city.strip():
        return None
    return city.strip(), state


def _nominatim(query: str) -> Place:
    cfg = settings.FUEL_OPTIMIZER
    try:
        resp = requests.get(
            cfg["NOMINATIM_URL"],
            params={"q": query, "format": "json", "limit": 1, "countrycodes": "us"},
            headers={"User-Agent": cfg["USER_AGENT"]},
            timeout=cfg["HTTP_TIMEOUT_SECONDS"],
        )
        resp.raise_for_status()
        results = resp.json()
    except requests.RequestException as exc:
        raise GeocodingError(f"Could not geocode '{query}': {exc}") from exc
    if not results:
        raise GeocodingError(f"No US location found for '{query}'.")
    r = results[0]
    return Place(query, r.get("display_name", query), float(r["lat"]), float(r["lon"]), "nominatim")


def geocode(query: str) -> Place:
    if not query or not query.strip():
        raise GeocodingError("Location must not be empty.")
    query = query.strip()

    m = _LATLNG_RE.match(query)
    if m:
        place = Place(query, query, float(m.group(1)), float(m.group(2)), "coordinates")
    else:
        place = None
        tail = re.split(r"[,\s]+", query.upper().strip(" ,"))[-1]
        if tail in CANADIAN_PROVINCES or tail in {"CANADA", "MEXICO", "UK"}:
            raise GeocodingError(f"'{query}' is not inside the USA.")
        split = _split_city_state(query)
        if split:
            hit = lookup_city(*split)
            if hit:
                place = Place(query, hit[2], hit[0], hit[1], "offline_city_table")
        if place is None:
            place = _nominatim(query)

    if not is_in_usa(place.lat, place.lng):
        raise GeocodingError(f"'{query}' is not inside the USA.")
    return place
