"""Load the OPIS fuel price sheet into the database, geocoded offline.

    python manage.py import_stations
    python manage.py import_stations --csv path/to/prices.csv

* Rows outside the 50 US states + DC (e.g. Canadian provinces) are skipped.
* Duplicate OPIS IDs are merged, keeping the lowest price.
* Each station gets the coordinates of its city from data/us_cities.csv,
  so no geocoding API is ever called (fast, free, repeatable).
"""

import csv
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from routing.models import FuelStation
from routing.services.geocoding import US_STATES, lookup_city
from routing.services.station_index import reset_index


class Command(BaseCommand):
    help = "Import fuel stations from the price CSV (offline geocoding)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--csv",
            default=str(Path(settings.BASE_DIR) / "data" / "fuel_prices.csv"),
            help="Path to the fuel prices CSV.",
        )

    def handle(self, *args, **opts):
        path = Path(opts["csv"])
        if not path.exists():
            raise CommandError(f"CSV not found: {path}")

        stats = {"rows": 0, "non_us": 0, "unmatched_city": 0, "duplicates_merged": 0}
        stations = {}
        unmatched = set()

        with open(path, newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                stats["rows"] += 1
                state = row["State"].strip().upper()
                if state not in US_STATES:
                    stats["non_us"] += 1
                    continue
                city = row["City"].strip()
                hit = lookup_city(city, state)
                if not hit:
                    stats["unmatched_city"] += 1
                    unmatched.add(f"{city}, {state}")
                    continue

                opis_id = int(row["OPIS Truckstop ID"])
                price = Decimal(row["Retail Price"].strip())
                if opis_id in stations:
                    stats["duplicates_merged"] += 1
                    if price >= stations[opis_id].price:
                        continue
                rack = row.get("Rack ID", "").strip()
                stations[opis_id] = FuelStation(
                    opis_id=opis_id,
                    name=row["Truckstop Name"].strip(),
                    address=row["Address"].strip(),
                    city=city.title(),
                    state=state,
                    rack_id=int(rack) if rack.isdigit() else None,
                    price=price,
                    latitude=hit[0],
                    longitude=hit[1],
                )

        with transaction.atomic():
            FuelStation.objects.all().delete()
            FuelStation.objects.bulk_create(stations.values(), batch_size=1000)
        reset_index()
        cache.clear()  # cached plans were priced with the old data

        self.stdout.write(self.style.SUCCESS(
            f"Imported {len(stations)} US stations from {stats['rows']} rows "
            f"(skipped {stats['non_us']} non-US rows, {stats['unmatched_city']} rows "
            f"with unknown city; merged {stats['duplicates_merged']} duplicates)."
        ))
        if unmatched:
            sample = ", ".join(sorted(unmatched)[:10])
            self.stdout.write(f"Unmatched cities (first 10): {sample}")
