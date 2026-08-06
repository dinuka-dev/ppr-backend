from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from scoring.scoring_tools_optimized import GoogleMapsClient, GoogleMapsAPIError

DEFAULT_LIMIT = 3


class GoogleMapsLocation(BaseModel):
    """Google-backed normalization of a location-search result.

    The field set intentionally mirrors the older Nominatim-shaped tool closely
    enough for the normalization agent prompt to keep working with minimal or
    no changes.
    """

    place_id: str
    osm_type: str | None = None
    osm_id: int | None = None
    lat: float
    lon: float
    display_name: str
    category: str | None = None
    type: str | None = None
    importance: float | None = None
    place_rank: int | None = None
    address: dict[str, str] = Field(default_factory=dict)
    boundingbox: list[str] = Field(default_factory=list)
    latitude: float | None = None
    longitude: float | None = None
    bounding_box: dict[str, float] | None = None
    formatted_address: str | None = None
    partial_match: bool = False
    types: list[str] = Field(default_factory=list)
    google_maps_url: str | None = None


def _address_dict(address_components: list[dict[str, Any]]) -> dict[str, str]:
    """Flatten Google address components into a simple dictionary."""

    address: dict[str, str] = {}
    for component in address_components:
        long_name = component.get("long_name")
        short_name = component.get("short_name")
        for component_type in component.get("types", []):
            if component_type == "political":
                continue
            if component_type == "country" and short_name:
                address.setdefault("country_code", short_name)
            if long_name:
                address.setdefault(component_type, long_name)
    return address


def _extract_bounds(result: dict[str, Any]) -> tuple[list[str], dict[str, float] | None]:
    """Convert Google viewport/bounds into Nominatim-like bounding structures."""

    geometry = result.get("geometry", {})
    bounds = geometry.get("bounds") or geometry.get("viewport") or {}
    northeast = bounds.get("northeast") or {}
    southwest = bounds.get("southwest") or {}

    south = southwest.get("lat")
    west = southwest.get("lng")
    north = northeast.get("lat")
    east = northeast.get("lng")

    if None in (south, west, north, east):
        return [], None

    boundingbox = [str(south), str(north), str(west), str(east)]
    bounding_box = {
        "min_lat": float(south),
        "max_lat": float(north),
        "min_lng": float(west),
        "max_lng": float(east),
    }
    return boundingbox, bounding_box


def _classify_result(types: list[str]) -> tuple[str | None, str | None]:
    """Derive coarse `category` and specific `type` labels from Google types."""

    if not types:
        return None, None

    primary_type = types[0]

    if primary_type in {
        "street_address",
        "premise",
        "subpremise",
        "route",
        "intersection",
        "plus_code",
    }:
        return "address", primary_type
    if primary_type in {"postal_code"}:
        return "postcode", primary_type
    if primary_type in {
        "locality",
        "postal_town",
        "administrative_area_level_3",
        "neighborhood",
        "sublocality",
        "sublocality_level_1",
    }:
        return "place", primary_type
    if primary_type in {
        "administrative_area_level_1",
        "administrative_area_level_2",
        "country",
        "colloquial_area",
    }:
        return "boundary", primary_type
    if primary_type in {"establishment", "point_of_interest"}:
        return "poi", primary_type
    return primary_type, primary_type


def _importance_score(result: dict[str, Any]) -> float | None:
    """Approximate a relevance score from Google geocoding signals."""

    geometry = result.get("geometry", {})
    location_type = geometry.get("location_type")
    partial_match = result.get("partial_match", False)

    score = 0.7
    if location_type == "ROOFTOP":
        score = 0.98
    elif location_type == "RANGE_INTERPOLATED":
        score = 0.9
    elif location_type == "GEOMETRIC_CENTER":
        score = 0.82
    elif location_type == "APPROXIMATE":
        score = 0.72

    if partial_match:
        score -= 0.15

    return round(max(0.0, min(score, 1.0)), 2)


def _place_rank(result: dict[str, Any]) -> int | None:
    """Approximate a rank value from Google geocode types."""

    types = result.get("types", [])
    if "street_address" in types:
        return 30
    if "premise" in types or "subpremise" in types:
        return 28
    if "postal_code" in types:
        return 25
    if "locality" in types or "postal_town" in types:
        return 16
    if "administrative_area_level_2" in types:
        return 12
    if "administrative_area_level_1" in types:
        return 8
    if "country" in types:
        return 4
    return 20 if types else None


def _google_maps_url(place_id: str) -> str:
    return f"https://www.google.com/maps/place/?q=place_id:{place_id}"


def _to_location(result: dict[str, Any]) -> GoogleMapsLocation:
    """Normalize a Google geocode result into the older search shape."""

    geometry = result.get("geometry", {})
    location = geometry.get("location", {})
    address_components = result.get("address_components", [])
    types = result.get("types", [])
    category, place_type = _classify_result(types)
    boundingbox, bounding_box = _extract_bounds(result)

    lat = float(location["lat"])
    lon = float(location["lng"])
    place_id = result["place_id"]
    display_name = result.get("formatted_address", "")

    return GoogleMapsLocation(
        place_id=place_id,
        lat=lat,
        lon=lon,
        latitude=lat,
        longitude=lon,
        display_name=display_name,
        formatted_address=display_name,
        category=category,
        type=place_type,
        importance=_importance_score(result),
        place_rank=_place_rank(result),
        address=_address_dict(address_components),
        boundingbox=boundingbox,
        bounding_box=bounding_box,
        partial_match=bool(result.get("partial_match", False)),
        types=types,
        google_maps_url=_google_maps_url(place_id),
    )


def fetch_locations(query: str, limit: int = DEFAULT_LIMIT) -> list[GoogleMapsLocation]:
    """Query Google Geocoding API for place candidates."""

    safe_limit = max(1, min(limit, 5))
    client = GoogleMapsClient.from_env()
    payload = client._get(
        "https://maps.googleapis.com/maps/api/geocode/json",
        {
            "key": client.api_key,
            "address": query,
            "language": "en",
        },
    )

    status = payload.get("status")
    if status not in {"OK", "ZERO_RESULTS"}:
        raise GoogleMapsAPIError(
            f"Geocoding request failed with status={status}: "
            f"{payload.get('error_message', 'no error message')}"
        )

    results = payload.get("results", [])[:safe_limit]
    return [_to_location(item) for item in results]


def search_location(
    query: str,
    limit: int = DEFAULT_LIMIT,
) -> list[GoogleMapsLocation] | str:
    """Search for a place with Google Maps.

    Args:
        query: Free-form place or address text.
        limit: Maximum number of matches to return, from 1 to 5.

    Returns:
        A list of Google-backed location candidates.
    """

    try:
        return fetch_locations(query=query, limit=limit)
    except Exception as exc:
        return (
            f"search_location failed: {exc}. "
            "Check the query text and Google Maps API key configuration, then try again."
        )


LOCATION_TOOLS = [search_location]
