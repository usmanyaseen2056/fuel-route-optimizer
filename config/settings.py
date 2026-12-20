"""Django settings for the Fuel Route Optimizer project."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me-in-production"
)
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "routing",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

# File-based cache survives server restarts, so a repeated route is answered
# without calling the routing API again.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": BASE_DIR / ".cache",
        "TIMEOUT": 60 * 60 * 24,  # 24 hours
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Fuel Route Optimizer API",
    "DESCRIPTION": (
        "Plans the cheapest fuel stops for a truck trip between two US "
        "locations, using one routing API call."
    ),
    "VERSION": "1.0.0",
}

# --- Fuel optimizer settings -------------------------------------------------
FUEL_OPTIMIZER = {
    "MAX_RANGE_MILES": 500,
    "MPG": 10,
    # Stations farther than this from the route are ignored. Widened
    # automatically if a stretch of road would otherwise have no stations.
    "CORRIDOR_MILES": 10,
    "CORRIDOR_FALLBACKS_MILES": [25, 50],
    # Purchases smaller than this are folded into the previous stop (fewer
    # stops for a few cents). 0 = pure mathematical optimum.
    "MIN_GALLONS_PER_STOP": 20,
    # First fill-up (billed at mile 0): prefer a station on the route within
    # this many route-miles, closest to the start point...
    "ORIGIN_ROUTE_WINDOW_MILES": 100,
    # ...and reject the trip only if no station is this close to the start.
    "ORIGIN_MAX_DISTANCE_MILES": 150,
    # Free routing API (OSRM, no API key). Override to point at your own server.
    "OSRM_BASE_URL": os.environ.get(
        "OSRM_BASE_URL", "https://router.project-osrm.org"
    ),
    # Free geocoder, only used when an input is not a "City, ST" pair or
    # "lat,lng" that we can resolve offline.
    "NOMINATIM_URL": os.environ.get(
        "NOMINATIM_URL", "https://nominatim.openstreetmap.org/search"
    ),
    "HTTP_TIMEOUT_SECONDS": 20,
    "USER_AGENT": "fuel-route-optimizer/1.0 (assessment project)",
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"routing": {"handlers": ["console"], "level": "INFO"}},
}
