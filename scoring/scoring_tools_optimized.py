"""Cost-controlled Google Maps tools for property-context agents.

This module is a drop-in alternative to :mod:`scoring.scoring_tools`. It keeps
the same seven public tool function names while preventing an AI agent from
requesting arbitrary Places field masks that can promote a request to an
Enterprise billing tier.

The original module remains the implementation source for HTTP requests and
response formatting. This module only changes the billing-sensitive request
models, fixed field masks, and tool guidance.

To try these tools, import this module's builder in the agent entry point:

```python
from scoring.scoring_tools_optimized import build_google_maps_tools
```
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator
from pydantic.json_schema import SkipJsonSchema
from pydantic_ai import Tool

from scoring import scoring_tools as original_tools


# Reuse the original value objects and non-billing-sensitive request models.
GoogleMapsAPIError = original_tools.GoogleMapsAPIError
LatLng = original_tools.LatLng
Viewport = original_tools.Viewport
CircleArea = original_tools.CircleArea
GeocodeLocationRequest = original_tools.GeocodeLocationRequest
ReverseGeocodeRequest = original_tools.ReverseGeocodeRequest
AreaPlaceInsightsRequest = original_tools.AreaPlaceInsightsRequest


# Nearby Search has no Essentials tier. This is the lowest-cost field mask that
# still gives the agent named, located, individually inspectable places.
NEARBY_SEARCH_PRO_FIELD_MASK = ",".join(
    [
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.location",
        "places.primaryType",
        "places.types",
        "places.businessStatus",
        "places.googleMapsUri",
    ]
)

# Text Search can return only IDs at no cost. Pro is retained as the default so
# existing agents still receive useful named results without a follow-up call.
TEXT_SEARCH_IDS_ONLY_FIELD_MASK = "places.id"
TEXT_SEARCH_PRO_FIELD_MASK = NEARBY_SEARCH_PRO_FIELD_MASK

# Place Details Essentials is useful when the name is already known. Pro is the
# default because displayName, businessStatus, primaryType, and googleMapsUri
# are Pro fields and are useful for agent explanations.
PLACE_DETAILS_ESSENTIALS_FIELD_MASK = ",".join(
    [
        "id",
        "formattedAddress",
        "location",
        "types",
    ]
)
PLACE_DETAILS_PRO_FIELD_MASK = ",".join(
    [
        "id",
        "displayName",
        "formattedAddress",
        "location",
        "primaryType",
        "types",
        "businessStatus",
        "googleMapsUri",
    ]
)


class DirectionsRequest(original_tools.DirectionsRequest):
    """Basic-tier route request.

    The optimized tool limits routes to ten intermediate waypoints and does
    not expose time-aware routing controls to the agent. This prevents traffic
    information and large waypoint requests from promoting a legacy Directions
    request to the Pro/Advanced tier.
    """

    waypoints: list[str] = Field(
        default_factory=list,
        max_length=10,
        description=(
            "Up to ten ordered intermediate waypoints in Google Directions format."
        ),
    )
    departure_time_unix: SkipJsonSchema[int | None] = Field(
        default=None,
        exclude=True,
        repr=False,
    )
    arrival_time_unix: SkipJsonSchema[int | None] = Field(
        default=None,
        exclude=True,
        repr=False,
    )

    @model_validator(mode="after")
    def reject_advanced_route_modifiers(self) -> "DirectionsRequest":
        """Reject request strings that can trigger Directions Advanced."""

        route_locations = [self.origin, self.destination, *self.waypoints]
        normalized_locations = [
            location.strip().lower() for location in route_locations
        ]
        advanced_prefixes = ("side_of_road:", "heading:")

        if any(
            location.startswith(advanced_prefixes)
            for location in normalized_locations
        ):
            raise ValueError(
                "Advanced route location modifiers are unavailable in the "
                "cost-optimized tool."
            )
        if any("optimize:true" in location for location in normalized_locations):
            raise ValueError(
                "Waypoint optimization is unavailable in the cost-optimized tool."
            )
        return self


class NearbyPlacesSearchRequest(original_tools.NearbyPlacesSearchRequest):
    """Nearby Search request locked to the Pro response-field tier."""

    field_mask: SkipJsonSchema[str] = Field(
        default=NEARBY_SEARCH_PRO_FIELD_MASK,
        exclude=True,
        repr=False,
    )


class TextPlacesSearchRequest(original_tools.TextPlacesSearchRequest):
    """Text Search request with a safe choice between IDs-only and Pro data."""

    field_mask: SkipJsonSchema[str] = Field(
        default=TEXT_SEARCH_PRO_FIELD_MASK,
        exclude=True,
        repr=False,
    )
    result_detail: Literal["ids_only", "pro"] = Field(
        default="pro",
        description=(
            "Use 'ids_only' when a Place ID is sufficient; use 'pro' when the "
            "agent needs names, addresses, types, locations, or Maps links."
        ),
    )


class PlaceDetailsRequest(original_tools.PlaceDetailsRequest):
    """Place Details request limited to Essentials or Pro response fields."""

    field_mask: SkipJsonSchema[str] = Field(
        default=PLACE_DETAILS_PRO_FIELD_MASK,
        exclude=True,
        repr=False,
    )
    detail_level: Literal["essentials", "pro"] = Field(
        default="pro",
        description=(
            "Use 'essentials' for address, location, and types only; use 'pro' "
            "when the agent also needs the display name, business status, "
            "primary type, or Google Maps link."
        ),
    )


def geocode_location(
    request: GeocodeLocationRequest,
) -> dict[str, Any] | str:
    """Resolve text to coordinates only when supplied property data lacks them.

    Args:
        request: Forward-geocoding request for an address, postcode, or locality.

    Returns:
        The original compact Geocoding API response.
    """

    return original_tools.geocode_location(request)


def reverse_geocode_location(
    request: ReverseGeocodeRequest,
) -> dict[str, Any] | str:
    """Resolve coordinates only when normalized locality data is unavailable.

    Args:
        request: Reverse-geocoding request for a coordinate.

    Returns:
        The original compact reverse-geocoding response.
    """

    return original_tools.reverse_geocode_location(request)


def get_route_directions(
    request: DirectionsRequest,
) -> dict[str, Any] | str:
    """Return basic route evidence for an explicit travel-time requirement.

    Use this tool when route-based travel time matters. Do not use it for
    straight-line proximity that can be inferred from already supplied
    coordinates.

    Args:
        request: Basic route request without traffic-aware time controls.

    Returns:
        The original compact Directions API response.
    """

    original_request_data = request.model_dump()
    original_request_data["departure_time_unix"] = None
    original_request_data["arrival_time_unix"] = None
    original_request = original_tools.DirectionsRequest.model_validate(
        original_request_data
    )
    return original_tools.get_route_directions(original_request)


def search_nearby_places(
    request: NearbyPlacesSearchRequest,
) -> dict[str, Any] | str:
    """Return individual nearby places using the fixed Nearby Search Pro tier.

    Use this tool only when the agent needs named, individual nearby places.
    For amenity counts, competition density, rating-filtered counts, or general
    area signals, use ``compute_area_place_insights`` instead.

    Args:
        request: Nearby search area, type filters, ranking, and result limit.

    Returns:
        A Nearby Search response containing only Pro-tier fields.
    """

    original_request_data = request.model_dump()
    original_request_data["field_mask"] = NEARBY_SEARCH_PRO_FIELD_MASK
    original_request = original_tools.NearbyPlacesSearchRequest.model_validate(
        original_request_data
    )
    return original_tools.search_nearby_places(original_request)


def search_places_by_text(
    request: TextPlacesSearchRequest,
) -> dict[str, Any] | str:
    """Search for a named business or landmark using IDs-only or Pro fields.

    Use this tool for a named chain, business, or landmark. For general
    category counts or area-density analysis, use
    ``compute_area_place_insights`` instead.

    Args:
        request: Text query, optional geographic scope, and safe detail level.

    Returns:
        A Text Search response containing IDs-only or Pro-tier fields.
    """

    field_masks = {
        "ids_only": TEXT_SEARCH_IDS_ONLY_FIELD_MASK,
        "pro": TEXT_SEARCH_PRO_FIELD_MASK,
    }
    original_request_data = request.model_dump(exclude={"result_detail"})
    original_request_data["field_mask"] = field_masks[request.result_detail]
    original_request = original_tools.TextPlacesSearchRequest.model_validate(
        original_request_data
    )
    return original_tools.search_places_by_text(original_request)


def get_place_details(
    request: PlaceDetailsRequest,
) -> dict[str, Any] | str:
    """Get Essentials or Pro details for one already selected place.

    Do not call this tool when a preceding search already returned the fields
    needed for the location assessment.

    Args:
        request: Place ID and a safe Essentials or Pro detail level.

    Returns:
        A Place Details response without Enterprise fields.
    """

    field_masks = {
        "essentials": PLACE_DETAILS_ESSENTIALS_FIELD_MASK,
        "pro": PLACE_DETAILS_PRO_FIELD_MASK,
    }
    original_request_data = request.model_dump(exclude={"detail_level"})
    original_request_data["field_mask"] = field_masks[request.detail_level]
    original_request = original_tools.PlaceDetailsRequest.model_validate(
        original_request_data
    )
    return original_tools.get_place_details(original_request)


def compute_area_place_insights(
    request: AreaPlaceInsightsRequest,
) -> dict[str, Any] | str:
    """Return low-cost area counts or Place IDs from Places Aggregate.

    This is the preferred first tool for amenity density, competition, demand
    signals, operating-status filters, price filters, and rating-filtered area
    evidence.

    Args:
        request: Area geometry, requested insight, and optional place filters.

    Returns:
        The original Places Aggregate response.
    """

    return original_tools.compute_area_place_insights(request)


TOOL_INPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "geocode_location": GeocodeLocationRequest.model_json_schema(),
    "reverse_geocode_location": ReverseGeocodeRequest.model_json_schema(),
    "get_route_directions": DirectionsRequest.model_json_schema(),
    "search_nearby_places": NearbyPlacesSearchRequest.model_json_schema(),
    "search_places_by_text": TextPlacesSearchRequest.model_json_schema(),
    "get_place_details": PlaceDetailsRequest.model_json_schema(),
    "compute_area_place_insights": AreaPlaceInsightsRequest.model_json_schema(),
}


GOOGLE_MAPS_TOOL_FUNCTIONS = [
    geocode_location,
    reverse_geocode_location,
    get_route_directions,
    search_nearby_places,
    search_places_by_text,
    get_place_details,
    compute_area_place_insights,
]


def build_google_maps_tools() -> list[Any]:
    """Build the seven optimized PydanticAI tool wrappers.

    Returns:
        Cost-controlled tools ready for ``Agent(tools=[...])``.
    """

    return [
        Tool(
            function,
            docstring_format="google",
            require_parameter_descriptions=True,
        )
        for function in GOOGLE_MAPS_TOOL_FUNCTIONS
    ]
