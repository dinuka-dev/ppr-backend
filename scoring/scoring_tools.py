"""Google Maps Platform tools for property-context agents.

These tools are intentionally generic. They expose live geographic, routing,
amenity, and area-insight lookups without encoding any scoring-criterion names
into the interface. That keeps the tool layer reusable across multiple judging
steps and agent prompts.

Typical usage with PydanticAI:

```python
from pydantic_ai import Agent
from tools import build_google_maps_tools

agent = Agent(
    "openai:gpt-4.1",
    tools=build_google_maps_tools(),
)
```

You can also import `GOOGLE_MAPS_TOOL_FUNCTIONS` and pass the plain functions
directly to `Agent(tools=[...])` if you do not need explicit `Tool(...)`
wrappers.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from pydantic_ai import Tool



DEFAULT_PLACES_FIELD_MASK = ",".join(
    [
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.location",
        "places.primaryType",
        "places.types",
        "places.rating",
        "places.userRatingCount",
        "places.businessStatus",
        "places.googleMapsUri",
    ]
)

DEFAULT_PLACE_DETAILS_FIELD_MASK = ",".join(
    [
        "id",
        "displayName",
        "formattedAddress",
        "location",
        "primaryType",
        "types",
        "rating",
        "userRatingCount",
        "businessStatus",
        "googleMapsUri",
        "websiteUri",
    ]
)


class GoogleMapsAPIError(RuntimeError):
    """Raised when a Google Maps Platform request fails."""


class LatLng(BaseModel):
    """A latitude/longitude coordinate pair.

    Attributes:
        latitude: Decimal latitude in the WGS84 coordinate system.
        longitude: Decimal longitude in the WGS84 coordinate system.
    """

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(description="Decimal latitude in WGS84.")
    longitude: float = Field(description="Decimal longitude in WGS84.")

    def as_maps_string(self) -> str:
        """Return the coordinate in `lat,lng` format for legacy APIs."""

        return f"{self.latitude},{self.longitude}"

    def as_payload(self) -> dict[str, float]:
        """Return the coordinate in the JSON shape used by newer APIs."""

        return {"latitude": self.latitude, "longitude": self.longitude}


class Viewport(BaseModel):
    """A rectangular viewport used for biasing or restricting search areas.

    Attributes:
        low: Southwest corner of the rectangle.
        high: Northeast corner of the rectangle.
    """

    model_config = ConfigDict(extra="forbid")

    low: LatLng = Field(description="Southwest corner of the viewport.")
    high: LatLng = Field(description="Northeast corner of the viewport.")

    def as_payload(self) -> dict[str, Any]:
        """Return the viewport in the JSON shape used by Places API."""

        return {"low": self.low.as_payload(), "high": self.high.as_payload()}

    def as_geocode_bounds(self) -> str:
        """Return the viewport in the `sw_lat,sw_lng|ne_lat,ne_lng` format."""

        return (
            f"{self.low.latitude},{self.low.longitude}|"
            f"{self.high.latitude},{self.high.longitude}"
        )


class CircleArea(BaseModel):
    """A circle used to scope place or area lookups.

    Attributes:
        center: Circle center point.
        radius_meters: Circle radius in meters.
    """

    model_config = ConfigDict(extra="forbid")

    center: LatLng = Field(description="Center point of the circle.")
    radius_meters: float = Field(
        ge=1,
        le=50_000,
        description="Circle radius in meters. Must be between 1 and 50000.",
    )

    def as_payload(self) -> dict[str, Any]:
        """Return the circle in the JSON shape used by Places APIs."""

        return {"center": self.center.as_payload(), "radius": self.radius_meters}


class GeocodeLocationRequest(BaseModel):
    """Input schema for forward geocoding.

    Why:
        Use this request when the agent needs a stable geographic anchor for a
        town, postcode, address, or place-like string before doing comparison
        or travel analysis.

    When:
        Use it when the available data is textual and you need coordinates,
        formatted addresses, or address components.

    Attributes:
        address: Address or plus code to geocode. Avoid mixed-intent free text.
        components: Component filters such as `{"country": "GB"}`.
        bounds: Optional viewport bias to influence ambiguous matches.
        region_code: Optional ccTLD region bias such as `gb`.
        language_code: Preferred response language.
        extra_computations: Optional extra response enrichments supported by
            Geocoding API v3, such as address descriptors.
    """

    model_config = ConfigDict(extra="forbid")

    address: str | None = Field(
        default=None,
        description="Address or plus code to geocode.",
    )
    components: dict[str, str] | None = Field(
        default=None,
        description=(
            "Optional component filters such as {'country': 'GB'} or "
            "{'postal_code': 'SW1A 1AA'}."
        ),
    )
    bounds: Viewport | None = Field(
        default=None,
        description="Optional viewport bias for ambiguous address resolution.",
    )
    region_code: str | None = Field(
        default=None,
        description="Optional two-character ccTLD region bias such as 'gb'.",
    )
    language_code: str | None = Field(
        default=None,
        description="Preferred language for formatted addresses and components.",
    )
    extra_computations: list[
        Literal["ADDRESS_DESCRIPTORS", "BUILDING_AND_ENTRANCES"]
    ] = Field(
        default_factory=list,
        description=(
            "Optional Geocoding API extras to include in the response when "
            "supported."
        ),
    )

    @model_validator(mode="after")
    def validate_address_or_components(self) -> "GeocodeLocationRequest":
        """Require at least one query method."""

        if not self.address and not self.components:
            raise ValueError("Provide either 'address', 'components', or both.")
        return self


class ReverseGeocodeRequest(BaseModel):
    """Input schema for reverse geocoding.

    Why:
        Use this request when you already have coordinates and need the
        surrounding administrative or postal context in a structured form.

    When:
        Use it before locality comparisons, market-area explanation, or any
        step that needs named political/locality components from coordinates.

    Attributes:
        location: Coordinate to reverse geocode.
        result_types: Optional result type filters such as `locality`.
        location_types: Optional location accuracy filters such as `ROOFTOP`.
        language_code: Preferred response language.
        region_code: Optional ccTLD region bias such as `gb`.
    """

    model_config = ConfigDict(extra="forbid")

    location: LatLng = Field(description="Coordinate to reverse geocode.")
    result_types: list[str] = Field(
        default_factory=list,
        description="Optional result type filters such as ['locality'].",
    )
    location_types: list[str] = Field(
        default_factory=list,
        description="Optional location accuracy filters such as ['ROOFTOP'].",
    )
    language_code: str | None = Field(
        default=None,
        description="Preferred language for the reverse-geocoded response.",
    )
    region_code: str | None = Field(
        default=None,
        description="Optional two-character ccTLD region bias such as 'gb'.",
    )


class DirectionsRequest(BaseModel):
    """Input schema for route and travel-time lookup.

    Why:
        Use this request when the agent needs route-based accessibility rather
        than straight-line distance.

    When:
        Use it when travel time, transit access, or route-level context matters
        more than raw coordinates.

    Attributes:
        origin: Route origin as an address, plus code, `lat,lng`, or
            `place_id:...` string.
        destination: Route destination in the same accepted formats as origin.
        mode: Travel mode to use for routing.
        alternatives: Whether to ask for alternative routes.
        waypoints: Optional ordered intermediate stops in Google Directions
            string format.
        avoid: Optional route avoidances such as tolls or highways.
        units: Unit system for textual distances in the response.
        region_code: Optional ccTLD region bias.
        language_code: Preferred language for route instructions.
        departure_time_unix: Future Unix timestamp for time-aware routing.
        arrival_time_unix: Unix timestamp for transit arrival targeting.
        transit_modes: Optional transit mode filters such as `bus` or `rail`.
        transit_routing_preference: Optional transit preference such as
            `less_walking`.
    """

    model_config = ConfigDict(extra="forbid")

    origin: str = Field(
        description=(
            "Origin as an address, plus code, 'lat,lng', or 'place_id:PLACE_ID'."
        )
    )
    destination: str = Field(
        description=(
            "Destination as an address, plus code, 'lat,lng', or "
            "'place_id:PLACE_ID'."
        )
    )
    mode: Literal["driving", "walking", "bicycling", "transit"] = Field(
        default="driving",
        description="Travel mode used for route calculation.",
    )
    alternatives: bool = Field(
        default=False,
        description="Whether to request alternative routes when available.",
    )
    waypoints: list[str] = Field(
        default_factory=list,
        description="Ordered intermediate waypoints in Google Directions format.",
    )
    avoid: list[Literal["tolls", "highways", "ferries", "indoor"]] = Field(
        default_factory=list,
        description="Optional route avoidances.",
    )
    units: Literal["metric", "imperial"] | None = Field(
        default=None,
        description="Optional unit system for text distance values.",
    )
    region_code: str | None = Field(
        default=None,
        description="Optional two-character ccTLD region bias such as 'gb'.",
    )
    language_code: str | None = Field(
        default=None,
        description="Preferred language for route instructions.",
    )
    departure_time_unix: int | None = Field(
        default=None,
        description="Future Unix timestamp used for time-aware routing.",
    )
    arrival_time_unix: int | None = Field(
        default=None,
        description="Unix timestamp for transit arrival targeting.",
    )
    transit_modes: list[Literal["bus", "subway", "train", "tram", "rail"]] = Field(
        default_factory=list,
        description="Optional transit mode filters for transit routing.",
    )
    transit_routing_preference: Literal[
        "less_walking", "fewer_transfers"
    ] | None = Field(
        default=None,
        description="Optional preference used only for transit routing.",
    )

    @model_validator(mode="after")
    def validate_transit_time_usage(self) -> "DirectionsRequest":
        """Validate transit-specific arguments."""

        if self.arrival_time_unix and self.departure_time_unix:
            raise ValueError(
                "Provide only one of 'departure_time_unix' or 'arrival_time_unix'."
            )
        if self.mode != "transit" and (
            self.arrival_time_unix
            or self.transit_modes
            or self.transit_routing_preference
        ):
            raise ValueError(
                "Transit-specific options can only be used when mode='transit'."
            )
        return self


class NearbyPlacesSearchRequest(BaseModel):
    """Input schema for nearby place discovery.

    Why:
        Use this request when the agent needs to inspect the physical and
        commercial context around a point.

    When:
        Use it when a place should be judged by nearby amenities, transport
        nodes, surrounding uses, or nearby operators within a radius.

    Attributes:
        area: Circle around the subject location to search within.
        included_types: Optional place types to include.
        excluded_types: Optional place types to exclude.
        included_primary_types: Optional primary place types to include.
        excluded_primary_types: Optional primary place types to exclude.
        max_result_count: Number of results to request, between 1 and 20.
        rank_preference: Whether to rank by popularity or distance.
        include_future_opening_businesses: Whether to include businesses that
            have not opened yet.
        language_code: Preferred response language.
        region_code: Optional CLDR region code such as `GB`.
        field_mask: Comma-separated response field mask.
    """

    model_config = ConfigDict(extra="forbid")

    area: CircleArea = Field(description="Circular search area around a point.")
    included_types: list[str] = Field(
        default_factory=list,
        description="Optional list of place types to include.",
    )
    excluded_types: list[str] = Field(
        default_factory=list,
        description="Optional list of place types to exclude.",
    )
    included_primary_types: list[str] = Field(
        default_factory=list,
        description="Optional list of primary place types to include.",
    )
    excluded_primary_types: list[str] = Field(
        default_factory=list,
        description="Optional list of primary place types to exclude.",
    )
    max_result_count: int = Field(
        default=10,
        ge=1,
        le=20,
        description="Maximum number of nearby places to return.",
    )
    rank_preference: Literal["POPULARITY", "DISTANCE"] = Field(
        default="POPULARITY",
        description="Ranking strategy for returned places.",
    )
    include_future_opening_businesses: bool = Field(
        default=False,
        description="Whether to include businesses that are expected to open.",
    )
    language_code: str | None = Field(
        default=None,
        description="Preferred language for place names and addresses.",
    )
    region_code: str | None = Field(
        default=None,
        description="Optional CLDR region code that affects address formatting.",
    )
    field_mask: str = Field(
        default=DEFAULT_PLACES_FIELD_MASK,
        description="Comma-separated Places API field mask.",
    )


class TextPlacesSearchRequest(BaseModel):
    """Input schema for text-based place search.

    Why:
        Use this request when the agent needs to search by a human concept such
        as a chain name, a landmark type, or a phrased local query.

    When:
        Use it when nearby search is too rigid and the search intent is better
        expressed as text.

    Attributes:
        text_query: Search text such as `hospital near Basildon`.
        included_type: Optional single type bias for the query.
        strict_type_filtering: Whether the included type should be enforced.
        include_future_opening_businesses: Whether to include businesses that
            have not opened yet.
        include_pure_service_area_businesses: Whether to include businesses
            without a public-facing physical location.
        location_bias_circle: Optional circular bias area.
        location_bias_rectangle: Optional rectangular bias area.
        location_restriction: Optional rectangular hard restriction area.
        page_size: Number of results to request, between 1 and 20.
        page_token: Token from a previous response for pagination.
        open_now: Whether to restrict results to places open now.
        min_rating: Optional minimum rating filter.
        price_levels: Optional Google Places price level filters.
        rank_preference: Optional text-search ranking preference.
        language_code: Preferred response language.
        region_code: Optional CLDR region code such as `GB`.
        field_mask: Comma-separated response field mask.
    """

    model_config = ConfigDict(extra="forbid")

    text_query: str = Field(description="Human-readable text query for Places API.")
    included_type: str | None = Field(
        default=None,
        description="Optional single type bias such as 'hospital' or 'store'.",
    )
    strict_type_filtering: bool = Field(
        default=False,
        description="Whether the included type should be enforced strictly.",
    )
    include_future_opening_businesses: bool = Field(
        default=False,
        description="Whether to include businesses expected to open in the future.",
    )
    include_pure_service_area_businesses: bool = Field(
        default=False,
        description="Whether to include businesses without public walk-in sites.",
    )
    location_bias_circle: CircleArea | None = Field(
        default=None,
        description="Optional circular bias area for the text search.",
    )
    location_bias_rectangle: Viewport | None = Field(
        default=None,
        description="Optional rectangular bias area for the text search.",
    )
    location_restriction: Viewport | None = Field(
        default=None,
        description="Optional rectangular hard restriction for the text search.",
    )
    page_size: int = Field(
        default=10,
        ge=1,
        le=20,
        description="Maximum number of places to return in one page.",
    )
    page_token: str | None = Field(
        default=None,
        description="Pagination token from a previous text-search response.",
    )
    open_now: bool = Field(
        default=False,
        description="Whether to return only places that are open now.",
    )
    min_rating: float | None = Field(
        default=None,
        ge=0,
        le=5,
        description="Optional minimum place rating filter.",
    )
    price_levels: list[
        Literal[
            "PRICE_LEVEL_FREE",
            "PRICE_LEVEL_INEXPENSIVE",
            "PRICE_LEVEL_MODERATE",
            "PRICE_LEVEL_EXPENSIVE",
            "PRICE_LEVEL_VERY_EXPENSIVE",
        ]
    ] = Field(
        default_factory=list,
        description="Optional Google Places price-level filters.",
    )
    rank_preference: Literal[
        "RANK_PREFERENCE_UNSPECIFIED",
        "DISTANCE",
    ] | None = Field(
        default=None,
        description="Optional ranking preference for text search.",
    )
    language_code: str | None = Field(
        default=None,
        description="Preferred language for place names and addresses.",
    )
    region_code: str | None = Field(
        default=None,
        description="Optional CLDR region code such as 'GB'.",
    )
    field_mask: str = Field(
        default=DEFAULT_PLACES_FIELD_MASK,
        description="Comma-separated Places API field mask.",
    )

    @model_validator(mode="after")
    def validate_search_area_options(self) -> "TextPlacesSearchRequest":
        """Disallow incompatible bias and restriction combinations."""

        bias_count = int(self.location_bias_circle is not None) + int(
            self.location_bias_rectangle is not None
        )
        if bias_count > 1:
            raise ValueError(
                "Provide at most one of 'location_bias_circle' or "
                "'location_bias_rectangle'."
            )
        if self.location_restriction and bias_count:
            raise ValueError(
                "Provide either location bias or location restriction, not both."
            )
        return self


class PlaceDetailsRequest(BaseModel):
    """Input schema for place detail lookup.

    Why:
        Use this request when the agent has a place ID and needs authoritative
        details for explanation or follow-up reasoning.

    When:
        Use it after nearby/text search or area-insight discovery when a result
        must be inspected in more detail.

    Attributes:
        place_id: Google place resource ID without the `places/` prefix.
        language_code: Preferred response language.
        region_code: Optional CLDR region code such as `GB`.
        field_mask: Comma-separated Place Details field mask.
    """

    model_config = ConfigDict(extra="forbid")

    place_id: str = Field(description="Google place ID without the 'places/' prefix.")
    language_code: str | None = Field(
        default=None,
        description="Preferred language for returned place details.",
    )
    region_code: str | None = Field(
        default=None,
        description="Optional CLDR region code such as 'GB'.",
    )
    field_mask: str = Field(
        default=DEFAULT_PLACE_DETAILS_FIELD_MASK,
        description="Comma-separated Place Details field mask.",
    )


class AreaPlaceInsightsRequest(BaseModel):
    """Input schema for aggregated place insight lookup.

    Why:
        Use this request when the agent needs area-level density or count
        signals rather than one-by-one place search results.

    When:
        Use it when judging an area by the concentration of specific place
        types, surrounding amenities, or operator-relevant place patterns.

    Attributes:
        circle_area: Circular area to aggregate over.
        region_place: Optional place resource name such as
            `places/ChIJdd4hrwug2EcRmSrV3Vo6llI`.
        custom_polygon: Optional polygon described as an ordered list of points.
        insights: Aggregate outputs to compute.
        included_types: Included place types. Required unless
            `included_primary_types` is supplied.
        included_primary_types: Included primary place types. Required unless
            `included_types` is supplied.
        operating_statuses: Optional operating-status filters. Omit to count
            only operational places.
        price_levels: Optional Google price-level filters.
        min_rating: Optional minimum rating filter.
        max_rating: Optional maximum rating filter.
    """

    model_config = ConfigDict(extra="forbid")

    circle_area: CircleArea | None = Field(
        default=None,
        description="Circular area to aggregate over.",
    )
    region_place: str | None = Field(
        default=None,
        description="Place resource name for a regional area such as 'places/...'.",
    )
    custom_polygon: list[LatLng] = Field(
        default_factory=list,
        description="Ordered polygon vertices for a custom area boundary.",
    )
    insights: list[Literal["INSIGHT_COUNT", "INSIGHT_PLACES"]] = Field(
        default_factory=lambda: ["INSIGHT_COUNT"],
        description="Aggregate outputs to compute for the requested area.",
    )
    included_types: list[str] = Field(
        default_factory=list,
        description=(
            "Place types to include in the aggregate. Required unless "
            "'included_primary_types' is supplied."
        ),
    )
    included_primary_types: list[str] = Field(
        default_factory=list,
        description=(
            "Primary place types to include in the aggregate. Required unless "
            "'included_types' is supplied."
        ),
    )
    operating_statuses: list[
        Literal[
            "OPERATING_STATUS_OPERATIONAL",
            "OPERATING_STATUS_PERMANENTLY_CLOSED",
            "OPERATING_STATUS_TEMPORARILY_CLOSED",
        ]
    ] = Field(
        default_factory=list,
        description=(
            "Optional operating-status filters. Leave empty to count only "
            "operational places, which is the API default."
        ),
    )
    price_levels: list[
        Literal[
            "PRICE_LEVEL_FREE",
            "PRICE_LEVEL_INEXPENSIVE",
            "PRICE_LEVEL_MODERATE",
            "PRICE_LEVEL_EXPENSIVE",
            "PRICE_LEVEL_VERY_EXPENSIVE",
        ]
    ] = Field(
        default_factory=list,
        description="Optional Google Places price-level filters.",
    )
    min_rating: float | None = Field(
        default=None,
        ge=0,
        le=5,
        description="Optional minimum place rating filter.",
    )
    max_rating: float | None = Field(
        default=None,
        ge=0,
        le=5,
        description="Optional maximum place rating filter.",
    )

    @model_validator(mode="after")
    def validate_area_selector(self) -> "AreaPlaceInsightsRequest":
        """Require exactly one area selector."""

        selectors = int(self.circle_area is not None) + int(self.region_place is not None)
        selectors += int(bool(self.custom_polygon))
        if selectors != 1:
            raise ValueError(
                "Provide exactly one area selector: 'circle_area', 'region_place', "
                "or 'custom_polygon'."
            )
        if self.min_rating is not None and self.max_rating is not None:
            if self.min_rating > self.max_rating:
                raise ValueError("'min_rating' cannot be greater than 'max_rating'.")
        if not self.included_types and not self.included_primary_types:
            raise ValueError(
                "Provide at least one included type via 'included_types' or "
                "'included_primary_types'."
            )
        return self


def _json_body(response: urllib.response.addinfourl) -> dict[str, Any]:
    """Parse a JSON HTTP response body."""

    return json.loads(response.read().decode("utf-8"))


class GoogleMapsClient:
    """Small HTTP client for Google Maps Platform web services.

    Args:
        api_key: Google Maps Platform API key.
        timeout_seconds: Per-request timeout in seconds.
    """

    def __init__(self, api_key: str, timeout_seconds: float = 30.0) -> None:
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds

    @classmethod
    def from_env(
        cls,
        env_var_names: tuple[str, ...] = (
            "GOOGLE_MAPS_API_KEY",
            "GOOGLE_API_KEY",
        ),
    ) -> "GoogleMapsClient":
        """Create a client from a supported environment variable."""

        for name in env_var_names:
            value = os.getenv(name)
            if value:
                return cls(api_key=value)
        raise GoogleMapsAPIError(
            "Missing Google Maps API key. Set GOOGLE_MAPS_API_KEY or GOOGLE_API_KEY."
        )

    def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        """Execute a GET request and return the decoded JSON payload."""

        filtered = {k: v for k, v in params.items() if v not in (None, "", [], {})}
        query = urllib.parse.urlencode(filtered, doseq=True)
        request = urllib.request.Request(f"{url}?{query}", method="GET")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as resp:
                return _json_body(resp)
        except urllib.error.HTTPError as exc:  # pragma: no cover - network path
            detail = exc.read().decode("utf-8", errors="replace")
            raise GoogleMapsAPIError(
                f"GET {url} failed with HTTP {exc.code}: {detail}"
            ) from exc
        except urllib.error.URLError as exc:  # pragma: no cover - network path
            raise GoogleMapsAPIError(f"GET {url} failed: {exc.reason}") from exc

    def _post(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Execute a POST request and return the decoded JSON payload."""

        request_headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self.api_key,
        }
        if headers:
            request_headers.update(headers)
        request = urllib.request.Request(
            url=url,
            data=json.dumps(payload).encode("utf-8"),
            headers=request_headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as resp:
                return _json_body(resp)
        except urllib.error.HTTPError as exc:  # pragma: no cover - network path
            detail = exc.read().decode("utf-8", errors="replace")
            raise GoogleMapsAPIError(
                f"POST {url} failed with HTTP {exc.code}: {detail}"
            ) from exc
        except urllib.error.URLError as exc:  # pragma: no cover - network path
            raise GoogleMapsAPIError(f"POST {url} failed: {exc.reason}") from exc


def _serialize_components(components: dict[str, str] | None) -> str | None:
    """Serialize geocoding component filters into Google format."""

    if not components:
        return None
    return "|".join(f"{key}:{value}" for key, value in components.items())


def _compact_google_geocode_result(result: dict[str, Any]) -> dict[str, Any]:
    """Trim geocoding responses to fields that are useful for agent reasoning."""

    geometry = result.get("geometry", {})
    return {
        "formatted_address": result.get("formatted_address"),
        "place_id": result.get("place_id"),
        "types": result.get("types", []),
        "partial_match": result.get("partial_match", False),
        "address_components": result.get("address_components", []),
        "location": geometry.get("location"),
        "location_type": geometry.get("location_type"),
        "viewport": geometry.get("viewport"),
        "bounds": geometry.get("bounds"),
        "plus_code": result.get("plus_code"),
    }


def _compact_directions_leg(leg: dict[str, Any]) -> dict[str, Any]:
    """Trim a route leg down to the fields most useful for scoring explanations."""

    return {
        "start_address": leg.get("start_address"),
        "end_address": leg.get("end_address"),
        "distance": leg.get("distance"),
        "duration": leg.get("duration"),
        "duration_in_traffic": leg.get("duration_in_traffic"),
        "departure_time": leg.get("departure_time"),
        "arrival_time": leg.get("arrival_time"),
        "steps_count": len(leg.get("steps", [])),
    }


def _compact_route(route: dict[str, Any]) -> dict[str, Any]:
    """Trim a directions route down to summary fields."""

    return {
        "summary": route.get("summary"),
        "warnings": route.get("warnings", []),
        "waypoint_order": route.get("waypoint_order", []),
        "copyrights": route.get("copyrights"),
        "legs": [_compact_directions_leg(leg) for leg in route.get("legs", [])],
    }


def _format_tool_error(tool_name: str, exc: Exception) -> str:
    """Format a tool error for LLM consumption.

    Args:
        tool_name: Name of the tool that failed.
        exc: Original exception raised during execution.

    Returns:
        A descriptive error string suitable for agent consumption.
    """

    return (
        f"{tool_name} failed: {exc}. "
        "Check whether the request shape, place types, area definition, "
        "field mask, or API key configuration is correct and try again."
    )


def geocode_location(request: GeocodeLocationRequest) -> dict[str, Any] | str:
    """Resolve a textual location into structured geographic data.

    Why:
        This tool converts an address, postcode, or place-like string into a
        stable geographic reference the agent can reuse across later lookups.

    When:
        Call this before route analysis or locality comparison when the agent
        only has text and needs coordinates, place IDs, or address components.

    Args:
        request: Forward-geocoding request with the address text and optional
            bias/filter settings.

    Returns:
        A compact geocoding response with status and normalized candidate
        results.

    Raises:
        GoogleMapsAPIError: If the API request fails or the response status is
            not successful.
    """

    try:
        client = GoogleMapsClient.from_env()
        params: dict[str, Any] = {"key": client.api_key}
        if request.address:
            params["address"] = request.address
        if request.components:
            params["components"] = _serialize_components(request.components)
        if request.bounds:
            params["bounds"] = request.bounds.as_geocode_bounds()
        if request.region_code:
            params["region"] = request.region_code
        if request.language_code:
            params["language"] = request.language_code
        if request.extra_computations:
            params["extra_computations"] = request.extra_computations

        payload = client._get("https://maps.googleapis.com/maps/api/geocode/json", params)
        status = payload.get("status")
        if status not in {"OK", "ZERO_RESULTS"}:
            raise GoogleMapsAPIError(
                f"Geocoding request failed with status={status}: "
                f"{payload.get('error_message', 'no error message')}"
            )
        return {
            "status": status,
            "results_count": len(payload.get("results", [])),
            "results": [
                _compact_google_geocode_result(result)
                for result in payload.get("results", [])
            ],
        }
    except Exception as exc:
        return _format_tool_error("geocode_location", exc)


def reverse_geocode_location(request: ReverseGeocodeRequest) -> dict[str, Any] | str:
    """Resolve coordinates into structured locality and address context.

    Why:
        This tool turns coordinates into named administrative and postal
        context that the agent can cite and compare.

    When:
        Call this when a property already has latitude/longitude and the agent
        needs reliable locality names instead of inferring them from free text.

    Args:
        request: Reverse-geocoding request with the subject coordinate and
            optional filters.

    Returns:
        A compact reverse-geocoding response with status and normalized
        candidate results.

    Raises:
        GoogleMapsAPIError: If the API request fails or the response status is
            not successful.
    """

    try:
        client = GoogleMapsClient.from_env()
        params: dict[str, Any] = {
            "key": client.api_key,
            "latlng": request.location.as_maps_string(),
        }
        if request.result_types:
            params["result_type"] = "|".join(request.result_types)
        if request.location_types:
            params["location_type"] = "|".join(request.location_types)
        if request.language_code:
            params["language"] = request.language_code
        if request.region_code:
            params["region"] = request.region_code

        payload = client._get(
            "https://maps.googleapis.com/maps/api/geocode/json",
            params,
        )
        status = payload.get("status")
        if status not in {"OK", "ZERO_RESULTS"}:
            raise GoogleMapsAPIError(
                f"Reverse geocoding request failed with status={status}: "
                f"{payload.get('error_message', 'no error message')}"
            )
        return {
            "status": status,
            "results_count": len(payload.get("results", [])),
            "results": [
                _compact_google_geocode_result(result)
                for result in payload.get("results", [])
            ],
        }
    except Exception as exc:
        return _format_tool_error("reverse_geocode_location", exc)


def get_route_directions(request: DirectionsRequest) -> dict[str, Any] | str:
    """Return route options and travel-time information between two points.

    Why:
        This tool provides route-based accessibility evidence rather than
        relying on straight-line distance or model intuition.

    When:
        Call this when the agent needs driving, walking, cycling, or transit
        travel time and route context between places.

    Args:
        request: Directions request with origin, destination, and routing
            preferences.

    Returns:
        A compact directions response containing route summaries and leg-level
        travel metrics.

    Raises:
        GoogleMapsAPIError: If the API request fails or the response status is
            not successful.
    """

    try:
        client = GoogleMapsClient.from_env()
        params: dict[str, Any] = {
            "key": client.api_key,
            "origin": request.origin,
            "destination": request.destination,
            "mode": request.mode,
            "alternatives": str(request.alternatives).lower(),
        }
        if request.waypoints:
            params["waypoints"] = "|".join(request.waypoints)
        if request.avoid:
            params["avoid"] = "|".join(request.avoid)
        if request.units:
            params["units"] = request.units
        if request.region_code:
            params["region"] = request.region_code
        if request.language_code:
            params["language"] = request.language_code
        if request.departure_time_unix is not None:
            params["departure_time"] = request.departure_time_unix
        if request.arrival_time_unix is not None:
            params["arrival_time"] = request.arrival_time_unix
        if request.transit_modes:
            params["transit_mode"] = "|".join(request.transit_modes)
        if request.transit_routing_preference:
            params["transit_routing_preference"] = request.transit_routing_preference

        payload = client._get(
            "https://maps.googleapis.com/maps/api/directions/json",
            params,
        )
        status = payload.get("status")
        if status not in {"OK", "ZERO_RESULTS"}:
            raise GoogleMapsAPIError(
                f"Directions request failed with status={status}: "
                f"{payload.get('error_message', 'no error message')}"
            )
        return {
            "status": status,
            "routes_count": len(payload.get("routes", [])),
            "routes": [_compact_route(route) for route in payload.get("routes", [])],
        }
    except Exception as exc:
        return _format_tool_error("get_route_directions", exc)


def search_nearby_places(request: NearbyPlacesSearchRequest) -> dict[str, Any] | str:
    """Search for places around a point within a radius.

    Why:
        This tool lets the agent inspect surrounding amenities, operators,
        transport nodes, and land-use context around a coordinate.

    When:
        Call this when the agent needs evidence about what exists near the
        subject location instead of relying on assumptions.

    Args:
        request: Nearby-search request with circle geometry, type filters, and
            response field selection.

    Returns:
        The Places API nearby-search response with the requested fields.

    Raises:
        GoogleMapsAPIError: If the API request fails.
    """

    try:
        client = GoogleMapsClient.from_env()
        payload: dict[str, Any] = {
            "locationRestriction": {"circle": request.area.as_payload()},
            "maxResultCount": request.max_result_count,
            "rankPreference": request.rank_preference,
            "includeFutureOpeningBusinesses": request.include_future_opening_businesses,
        }
        if request.included_types:
            payload["includedTypes"] = request.included_types
        if request.excluded_types:
            payload["excludedTypes"] = request.excluded_types
        if request.included_primary_types:
            payload["includedPrimaryTypes"] = request.included_primary_types
        if request.excluded_primary_types:
            payload["excludedPrimaryTypes"] = request.excluded_primary_types
        if request.language_code:
            payload["languageCode"] = request.language_code
        if request.region_code:
            payload["regionCode"] = request.region_code

        response = client._post(
            "https://places.googleapis.com/v1/places:searchNearby",
            payload,
            headers={"X-Goog-FieldMask": request.field_mask},
        )
        return {
            "requested_field_mask": request.field_mask,
            "places_count": len(response.get("places", [])),
            "places": response.get("places", []),
            "routing_summaries": response.get("routingSummaries", []),
        }
    except Exception as exc:
        return _format_tool_error("search_nearby_places", exc)


def search_places_by_text(request: TextPlacesSearchRequest) -> dict[str, Any] | str:
    """Search for places using a human-readable query string.

    Why:
        This tool supports concept-driven lookups such as chains, landmarks,
        categories, and phrased local searches that are awkward for strict
        nearby-search filtering.

    When:
        Call this when the agent can express the search intent more naturally
        as text than as pure type filters.

    Args:
        request: Text-search request with query text, optional area scoping,
            and response field selection.

    Returns:
        The Places API text-search response with the requested fields.

    Raises:
        GoogleMapsAPIError: If the API request fails.
    """

    try:
        client = GoogleMapsClient.from_env()
        payload: dict[str, Any] = {
            "textQuery": request.text_query,
            "pageSize": request.page_size,
            "openNow": request.open_now,
            "includeFutureOpeningBusinesses": request.include_future_opening_businesses,
            "includePureServiceAreaBusinesses": request.include_pure_service_area_businesses,
        }
        if request.included_type:
            payload["includedType"] = request.included_type
            payload["strictTypeFiltering"] = request.strict_type_filtering
        if request.location_bias_circle:
            payload["locationBias"] = {"circle": request.location_bias_circle.as_payload()}
        if request.location_bias_rectangle:
            payload["locationBias"] = {"rectangle": request.location_bias_rectangle.as_payload()}
        if request.location_restriction:
            payload["locationRestriction"] = {
                "rectangle": request.location_restriction.as_payload()
            }
        if request.page_token:
            payload["pageToken"] = request.page_token
        if request.min_rating is not None:
            payload["minRating"] = request.min_rating
        if request.price_levels:
            payload["priceLevels"] = request.price_levels
        if request.rank_preference:
            payload["rankPreference"] = request.rank_preference
        if request.language_code:
            payload["languageCode"] = request.language_code
        if request.region_code:
            payload["regionCode"] = request.region_code

        response = client._post(
            "https://places.googleapis.com/v1/places:searchText",
            payload,
            headers={"X-Goog-FieldMask": request.field_mask},
        )
        return {
            "requested_field_mask": request.field_mask,
            "places_count": len(response.get("places", [])),
            "places": response.get("places", []),
            "next_page_token": response.get("nextPageToken"),
        }
    except Exception as exc:
        return _format_tool_error("search_places_by_text", exc)


def get_place_details(request: PlaceDetailsRequest) -> dict[str, Any] | str:
    """Return authoritative details for a specific Google place.

    Why:
        This tool lets the agent inspect a place in depth once it already knows
        which place it wants to reason about.

    When:
        Call this after nearby search, text search, or area insights when a
        specific place needs richer evidence.

    Args:
        request: Place-details request with the target place ID and field mask.

    Returns:
        The requested Place Details payload.

    Raises:
        GoogleMapsAPIError: If the API request fails.
    """

    try:
        client = GoogleMapsClient.from_env()
        query_params: dict[str, Any] = {}
        if request.language_code:
            query_params["languageCode"] = request.language_code
        if request.region_code:
            query_params["regionCode"] = request.region_code

        base_url = f"https://places.googleapis.com/v1/places/{request.place_id}"
        filtered = {
            key: value for key, value in query_params.items() if value not in (None, "")
        }
        query = urllib.parse.urlencode(filtered, doseq=True)
        url = base_url if not query else f"{base_url}?{query}"
        http_request = urllib.request.Request(
            url=url,
            headers={
                "X-Goog-Api-Key": client.api_key,
                "X-Goog-FieldMask": request.field_mask,
            },
            method="GET",
        )
        with urllib.request.urlopen(http_request, timeout=client.timeout_seconds) as resp:
            payload = _json_body(resp)
        return {"requested_field_mask": request.field_mask, "place": payload}
    except urllib.error.HTTPError as exc:  # pragma: no cover - network path
        detail = exc.read().decode("utf-8", errors="replace")
        return _format_tool_error(
            "get_place_details",
            GoogleMapsAPIError(
                f"Place Details request failed with HTTP {exc.code}: {detail}"
            ),
        )
    except urllib.error.URLError as exc:  # pragma: no cover - network path
        return _format_tool_error(
            "get_place_details",
            GoogleMapsAPIError(f"Place Details request failed: {exc.reason}"),
        )
    except Exception as exc:
        return _format_tool_error("get_place_details", exc)


def compute_area_place_insights(request: AreaPlaceInsightsRequest) -> dict[str, Any] | str:
    """Compute aggregated place insights for an area.

    Why:
        This tool produces area-level density and count signals that are more
        informative than isolated place lookups when judging an area as a whole.

    When:
        Call this when the agent needs aggregated evidence about surrounding
        place patterns, not just a list of nearby venues.

    Args:
        request: Area-insights request with area geometry and aggregate filters.

    Returns:
        The Places Aggregate API response, typically including a count and/or
        matching place resource names.

    Raises:
        GoogleMapsAPIError: If the API request fails.
    """

    try:
        client = GoogleMapsClient.from_env()
        location_filter: dict[str, Any]
        if request.circle_area:
            location_filter = {"circle": {"latLng": request.circle_area.center.as_payload(), "radius": request.circle_area.radius_meters}}
        elif request.region_place:
            location_filter = {"region": {"place": request.region_place}}
        else:
            location_filter = {
                "customArea": {
                    "polygon": {
                        "coordinates": [point.as_payload() for point in request.custom_polygon]
                    }
                }
            }

        filter_payload: dict[str, Any] = {"locationFilter": location_filter}
        if request.included_types or request.included_primary_types:
            type_filter: dict[str, Any] = {}
            if request.included_types:
                type_filter["includedTypes"] = request.included_types
            if request.included_primary_types:
                type_filter["includedPrimaryTypes"] = request.included_primary_types
            filter_payload["typeFilter"] = type_filter
        if request.operating_statuses:
            filter_payload["operatingStatus"] = request.operating_statuses
        if request.price_levels:
            filter_payload["priceLevels"] = request.price_levels
        if request.min_rating is not None or request.max_rating is not None:
            rating_filter: dict[str, Any] = {}
            if request.min_rating is not None:
                rating_filter["minRating"] = request.min_rating
            if request.max_rating is not None:
                rating_filter["maxRating"] = request.max_rating
            filter_payload["ratingFilter"] = rating_filter

        response = client._post(
            "https://areainsights.googleapis.com/v1:computeInsights",
            {"insights": request.insights, "filter": filter_payload},
        )
        return {
            "insights_requested": request.insights,
            "count": response.get("count"),
            "place_insights": response.get("placeInsights", []),
            "raw_response": response,
        }
    except Exception as exc:
        return _format_tool_error("compute_area_place_insights", exc)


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
    """Build PydanticAI `Tool(...)` wrappers with strict docstring parsing.

    Why:
        Explicit `Tool(...)` wrappers let you enforce docstring parsing and
        parameter-description requirements when registering reusable tools.

    When:
        Use this helper when constructing an agent from externally defined tools
        instead of decorating the tools on the agent instance directly.

    Returns:
        A list of `Tool` instances ready for `Agent(tools=[...])`.
    """

    return [
        Tool(
            func,
            docstring_format="google",
            require_parameter_descriptions=True,
        )
        for func in GOOGLE_MAPS_TOOL_FUNCTIONS
    ]
