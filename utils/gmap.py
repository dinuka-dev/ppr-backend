#!/usr/bin/env python3
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from scrapling.fetchers import FetcherSession


# Captured Google Maps autocomplete envelope for the United Kingdom.
# Centre point: approx. lat=52.4862, lon=-1.8904 (Birmingham – central UK).
# Only the leading !2i{ech} value must track the current query length.
PB_TEMPLATE = (
    "!2i{ech}!4m12!1m3!1d456242.2829395079!2d-1.8904!3d52.4862!"
    "2m3!1f0!2f0!3f0!3m2!1i1200!2i692!4f13.1!7i20!10b1!12m26!1m5!18b1!30b1!"
    "31m1!1b1!34e1!2m4!5m1!6e2!20e3!39b1!10b1!12b1!13b1!16b1!17m1!3e1!20m4!"
    "5e2!6b1!8b1!14b1!46m1!1b0!96b1!99b1!19m4!2m3!1i360!2i120!4i8!20m57!2m2!"
    "1i203!2i100!3m2!2i4!5b1!6m6!1m2!1i86!2i86!1m2!1i408!2i240!7m33!1m3!1e1!"
    "2b0!3e3!1m3!1e2!2b1!3e2!1m3!1e2!2b0!3e3!1m3!1e8!2b0!3e3!1m3!1e10!2b0!"
    "3e3!1m3!1e10!2b1!3e2!1m3!1e10!2b0!3e4!1m3!1e9!2b1!3e2!2b1!9b0!15m8!1m7!"
    "1m2!1m1!1e2!2m2!1i195!2i195!3i20!22m3!1scodex!7e81!17scodex%3A32!23m2!"
    "4b1!10b1!24m109!1m27!13m9!2b1!3b1!4b1!6i1!8b1!9b1!14b1!20b1!25b1!18m16!"
    "3b1!4b1!5b1!6b1!9b1!13b1!14b1!17b1!20b1!21b1!22b1!32b1!33m1!1b1!34b1!"
    "36e2!10m1!8e3!11m1!3e1!17b1!20m2!1e3!1e6!24b1!25b1!26b1!27b1!29b1!30m1!"
    "2b1!36b1!37b1!39m3!2m2!2i1!3i1!43b1!52b1!54m1!1b1!55b1!56m1!1b1!61m2!"
    "1m1!1e1!65m5!3m4!1m3!1m2!1i224!2i298!72m22!1m8!2b1!5b1!7b1!12m4!1b1!"
    "2b1!4m1!1e1!4b1!8m10!1m6!4m1!1e1!4m1!1e3!4m1!1e4!3sother_user_google_review_posts__and__hotel_and_vr_partner_review_posts!"
    "6m1!1e1!9b1!89b1!90m2!1m1!1e2!98m3!1b1!2b1!3b1!103b1!113b1!114m3!1b1!"
    "2m1!1b1!117b1!122m1!1b1!126b1!127b1!128m1!1b0!26m4!2m3!1i80!2i92!4i8!"
    "34m19!2b1!3b1!4b1!6b1!8m6!1b1!3b1!4b1!5b1!6b1!7b1!9b1!12b1!14b1!20b1!"
    "23b1!25b1!26b1!31b1!37m1!1e81!47m0!49m10!3b1!6m2!1b1!2b1!7m2!1e3!2b1!"
    "8b1!9b1!10e2!61b1!67m5!7b1!10b1!14b1!15m1!1b0!69i772!77b1"
)


class GeocodeError(Exception):
    pass


class GeocodeBlockedError(GeocodeError):
    pass


@dataclass
class Suggestion:
    full_text: str | None
    primary_text: str | None
    secondary_text: str | None
    latitude: float | None
    longitude: float | None
    place_ref: str | None


def dig(value: Any, *path: int) -> Any:
    current = value
    for index in path:
        if not isinstance(current, list) or index >= len(current):
            return None
        current = current[index]
    return current


class GoogleMapsAutocompleteClient:
    def __init__(self, delay_seconds: float = 0.0, retries: int = 3) -> None:
        self.delay_seconds = delay_seconds
        self.retries = retries
        self.session_factory = FetcherSession(
            impersonate="chrome",
            stealthy_headers=True,
            headers={"referer": "https://www.google.com/"},
        )
        self.session = None

    def __enter__(self) -> "GoogleMapsAutocompleteClient":
        self.session = self.session_factory.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.session_factory.__exit__(exc_type, exc, tb)
        self.session = None

    def lookup(self, query: str) -> list[Suggestion]:
        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                suggestions = self._lookup_once(query)
                if self.delay_seconds > 0:
                    time.sleep(self.delay_seconds)
                return suggestions
            except GeocodeBlockedError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt == self.retries:
                    break
                time.sleep(min(2.0, 0.5 * attempt))
        raise GeocodeError(str(last_error) if last_error else "lookup failed")

    def _lookup_once(self, query: str) -> list[Suggestion]:
        params = {
            "tbm": "map",
            "gs_ri": "maps",
            "suggest": "p",
            "authuser": "0",
            "hl": "en",
            "gl": "gb",          # United Kingdom locale
            "q": query,
            "ech": str(len(query)),
            "pb": PB_TEMPLATE.format(ech=len(query)),
        }
        url = "https://www.google.com/s?" + urlencode(params)
        if self.session is None:
            raise GeocodeError("Autocomplete session is not initialized")
        response = self.session.get(url)
        body = response.body.decode("utf-8", "replace")

        if response.status in {403, 429} or body.lstrip().startswith("<!DOCTYPE html>"):
            raise GeocodeBlockedError(
                f"Google returned a block/challenge page (status={response.status})"
            )
        if response.status != 200:
            raise GeocodeError(f"Unexpected HTTP status: {response.status}")
        if not body.startswith(")]}'"):
            raise GeocodeError("Unexpected autocomplete response prefix")

        payload = json.loads(body[5:])
        wrappers = dig(payload, 0, 1) or []
        suggestions: list[Suggestion] = []

        for wrapper in wrappers:
            details = dig(wrapper, 22)
            if not isinstance(details, list):
                continue

            suggestions.append(
                Suggestion(
                    full_text=dig(details, 0, 0),
                    primary_text=dig(details, 1, 0),
                    secondary_text=dig(details, 2, 0),
                    latitude=dig(details, 11, 2),
                    longitude=dig(details, 11, 3),
                    place_ref=dig(details, 14, 1),
                )
            )

        return suggestions


def extract_location(query: str, retries: int = 3) -> dict[str, Any] | None:
    """
    Search Google Maps Autocomplete for the given query.
    Returns a dictionary with the first suggestion's details if found, else None.
    
    Returned dictionary format:
        {
            "full_text": str | None,
            "primary_text": str | None,
            "latitude": float | None,
            "longitude": float | None,
            "place_ref": str | None
        }
    """
    if not query or not query.strip():
        return None

    with GoogleMapsAutocompleteClient(retries=retries) as client:
        try:
            suggestions = client.lookup(query)
            if not suggestions:
                return None
            
            first = suggestions[0]
            return {
                "full_text": first.full_text,
                "primary_text": first.primary_text,
                "latitude": first.latitude,
                "longitude": first.longitude,
                "place_ref": first.place_ref
            }
        except GeocodeBlockedError as e:
            print(f"Blocked by Google Maps: {e}")
            return None
        except Exception as e:
            print(f"Error fetching location: {e}")
            return None

if __name__ == "__main__":
    # Test with a valid address
    address1 = "Unit 5 Kinetica, 13 Ramsgate Street, London, E8 2NA"
    print(f"Query: {address1}")
    location1 = extract_location(address1, retries=5)
    print(location1)
    print("\n")