from urllib.parse import urlencode

from django.shortcuts import render
from django.urls import reverse
from drf_spectacular.utils import OpenApiExample, extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import RouteRequestSerializer
from .services.geocoding import GeocodingError
from .services.optimizer import InfeasibleRouteError
from .services.planner import plan_trip
from .services.routing_client import NoRouteError, RoutingError
from .services.station_index import get_index


def _run(request, data):
    """Validate input, plan the trip, map errors to clean HTTP responses."""
    ser = RouteRequestSerializer(data=data)
    if not ser.is_valid():
        return None, Response(ser.errors, status=status.HTTP_400_BAD_REQUEST)
    v = ser.validated_data
    try:
        result = plan_trip(v["start"], v["finish"], v.get("mpg"),
                           v.get("max_range_miles"), v.get("corridor_miles"),
                           v.get("min_gallons_per_stop"))
    except GeocodingError as exc:
        return None, Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except InfeasibleRouteError as exc:
        return None, Response({"error": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
    except NoRouteError as exc:
        return None, Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except RoutingError as exc:
        return None, Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

    result = dict(result)  # shallow copy: never mutate the cached object
    params = {"start": v["start"], "finish": v["finish"]}
    for k in ("mpg", "max_range_miles", "corridor_miles", "min_gallons_per_stop"):
        if v.get(k) is not None:
            params[k] = v[k]
    result["map_url"] = request.build_absolute_uri(reverse("route-map") + "?" + urlencode(params))
    if not v.get("include_geometry", True):
        result["route"] = {k: val for k, val in result["route"].items() if k != "geometry"}
    return result, None


class RoutePlanView(APIView):
    """Plan the cheapest fuel stops between two US locations."""

    @extend_schema(
        request=RouteRequestSerializer,
        examples=[OpenApiExample("New York to Los Angeles",
                                 value={"start": "New York, NY", "finish": "Los Angeles, CA"})],
        responses={200: dict},
    )
    def post(self, request):
        result, error = _run(request, request.data)
        return error or Response(result)

    @extend_schema(parameters=[RouteRequestSerializer], responses={200: dict})
    def get(self, request):
        result, error = _run(request, request.query_params)
        return error or Response(result)


class HealthView(APIView):
    @extend_schema(responses={200: dict})
    def get(self, request):
        return Response({"status": "ok", "stations_loaded": len(get_index())})


def route_map(request):
    """Interactive Leaflet map of the route and the chosen fuel stops."""
    result, error = _run(request, request.GET)
    if error is not None:
        message = error.data.get("error") or " ".join(
            f"{field}: {' '.join(map(str, problems))}" for field, problems in error.data.items())
        return render(request, "routing/map.html", {"error": message},
                      status=error.status_code)
    return render(request, "routing/map.html", {"result": result})
