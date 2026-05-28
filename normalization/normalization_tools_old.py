from __future__ import annotations

from dataclasses import dataclass

import requests
import logfire
from pydantic import BaseModel, Field
from pydantic_ai import RunContext
import time
import random

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
DEFAULT_LIMIT = 3


class NominatimLocation(BaseModel):
    place_id: int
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


def fetch_locations(query: str, limit: int = DEFAULT_LIMIT) -> list[NominatimLocation]:
    print(f"***TOOL CALL***: Fetching locations for query: '{query}' with limit: {limit}")
    safe_limit = max(1, min(limit, 5))
    params = {
        "q": query,
        "format": "jsonv2",
        "limit": safe_limit,
        "addressdetails": 1,
        "namedetails": 1,
        "extratags": 1,
    }

    headers = {
        "User-Agent": "property-matching-system-ai-agent/0.1",
        "Accept-Language": "en",
    }

    response = requests.get(NOMINATIM_URL, params=params, headers=headers, timeout=30.0)
    response.raise_for_status()
    payload = response.json()
    results = [NominatimLocation.model_validate(item) for item in payload]
    return results


def search_location(
    query: str,
    limit: int = DEFAULT_LIMIT,
) -> list[NominatimLocation]:
    """Search for a place with Nominatim.

    Args:
        query: Free-form place or address text.
        limit: Maximum number of matches to return, from 1 to 5.

    PS: Nominatim API have rate limiting (1 req/sec) so if any error occurs, try again with random delay.
    """
    try:
        res = fetch_locations(query=query, limit=limit)
    except Exception as e:
        print("Error fetching locations:", e)
        print("Query:", query)
        print("trying again...")
        time.sleep(random.randint(1, 3))
        res = fetch_locations(query=query, limit=limit)

    return res


LOCATION_TOOLS = [search_location]
