from rest_framework import serializers


class RouteRequestSerializer(serializers.Serializer):
    start = serializers.CharField(
        max_length=200,
        help_text='Start location in the USA: "City, ST", "lat,lng" or a full address.',
    )
    finish = serializers.CharField(
        max_length=200,
        help_text='Finish location in the USA: "City, ST", "lat,lng" or a full address.',
    )
    mpg = serializers.FloatField(required=False, min_value=1, max_value=100,
                                 help_text="Miles per gallon (default 10).")
    max_range_miles = serializers.FloatField(required=False, min_value=50, max_value=3000,
                                             help_text="Range on a full tank (default 500).")
    corridor_miles = serializers.FloatField(required=False, min_value=1, max_value=50,
                                            help_text="Max distance of a station from the route (default 10).")
    min_gallons_per_stop = serializers.FloatField(
        required=False, min_value=0, max_value=100,
        help_text="Skip stops that would buy less than this (default 10, 0 = pure optimum).")
    include_geometry = serializers.BooleanField(required=False, default=True,
                                                help_text="Include the route line (GeoJSON).")
