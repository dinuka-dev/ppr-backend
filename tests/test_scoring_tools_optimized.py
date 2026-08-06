import ast
import json
import os
import pathlib
import unittest
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from scoring import scoring_tools_optimized as optimized_tools


TEST_ENV = {"GOOGLE_MAPS_API_KEY": "test-key"}


def sent_headers(request) -> dict[str, str]:
    """Return the headers of a urllib Request with lowercase keys."""

    return {key.lower(): value for key, value in request.header_items()}


class OptimizedModuleIndependenceTests(unittest.TestCase):
    def test_module_does_not_import_from_the_scoring_package(self):
        """The optimized module must stand alone so the old one can be deleted."""

        source = pathlib.Path(optimized_tools.__file__).read_text()
        imported_modules: set[str] = set()

        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported_modules.add(node.module)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imported_modules.add(alias.name)

        self.assertEqual(
            {name for name in imported_modules if name.startswith("scoring")},
            set(),
        )

    def test_module_owns_the_client_used_by_other_packages(self):
        self.assertTrue(hasattr(optimized_tools, "GoogleMapsClient"))
        self.assertTrue(hasattr(optimized_tools, "GoogleMapsAPIError"))
        self.assertTrue(issubclass(optimized_tools.GoogleMapsAPIError, RuntimeError))


class OptimizedToolSchemaTests(unittest.TestCase):
    def test_billing_sensitive_fields_are_hidden_from_agent_schemas(self):
        route_fields = optimized_tools.TOOL_INPUT_SCHEMAS[
            "get_route_directions"
        ]["properties"]
        nearby_fields = optimized_tools.TOOL_INPUT_SCHEMAS[
            "search_nearby_places"
        ]["properties"]
        text_fields = optimized_tools.TOOL_INPUT_SCHEMAS[
            "search_places_by_text"
        ]["properties"]
        detail_fields = optimized_tools.TOOL_INPUT_SCHEMAS[
            "get_place_details"
        ]["properties"]

        self.assertNotIn("departure_time_unix", route_fields)
        self.assertNotIn("arrival_time_unix", route_fields)
        self.assertNotIn("field_mask", nearby_fields)
        self.assertNotIn("field_mask", text_fields)
        self.assertNotIn("field_mask", detail_fields)
        self.assertIn("result_detail", text_fields)
        self.assertIn("detail_level", detail_fields)

    def test_area_insights_exposes_only_valid_operating_statuses(self):
        operating_statuses = optimized_tools.TOOL_INPUT_SCHEMAS[
            "compute_area_place_insights"
        ]["properties"]["operating_statuses"]

        self.assertEqual(
            operating_statuses["items"]["enum"],
            [
                "OPERATING_STATUS_OPERATIONAL",
                "OPERATING_STATUS_PERMANENTLY_CLOSED",
                "OPERATING_STATUS_TEMPORARILY_CLOSED",
            ],
        )

    def test_builder_keeps_the_same_seven_public_tool_names(self):
        function_names = [
            function.__name__
            for function in optimized_tools.GOOGLE_MAPS_TOOL_FUNCTIONS
        ]

        self.assertEqual(
            function_names,
            [
                "geocode_location",
                "reverse_geocode_location",
                "get_route_directions",
                "search_nearby_places",
                "search_places_by_text",
                "get_place_details",
                "compute_area_place_insights",
            ],
        )
        self.assertEqual(len(optimized_tools.build_google_maps_tools()), 7)


class OptimizedBillingGuardTests(unittest.TestCase):
    def setUp(self):
        self.area = optimized_tools.CircleArea(
            center=optimized_tools.LatLng(
                latitude=51.5074,
                longitude=-0.1278,
            ),
            radius_meters=1_000,
        )

    def patched_post(self, response: dict | None = None):
        return patch.object(
            optimized_tools.GoogleMapsClient,
            "_post",
            return_value=response if response is not None else {"places": []},
        )

    def patched_urlopen(self, payload: dict):
        response = MagicMock()
        response.read.return_value = json.dumps(payload).encode("utf-8")
        context = MagicMock()
        context.__enter__.return_value = response
        return patch.object(
            optimized_tools.urllib.request,
            "urlopen",
            return_value=context,
        )

    def test_a_raw_field_mask_is_not_an_accepted_request_field(self):
        rejected_requests = [
            (
                optimized_tools.NearbyPlacesSearchRequest,
                {"area": self.area, "field_mask": "places.rating"},
            ),
            (
                optimized_tools.TextPlacesSearchRequest,
                {"text_query": "Paddington", "field_mask": "places.rating"},
            ),
            (
                optimized_tools.PlaceDetailsRequest,
                {"place_id": "place-id", "field_mask": "rating,websiteUri"},
            ),
        ]

        for model, request_data in rejected_requests:
            with self.subTest(model=model.__name__):
                with self.assertRaises(ValidationError):
                    model(**request_data)

    def test_nearby_search_always_sends_the_pro_field_mask(self):
        request = optimized_tools.NearbyPlacesSearchRequest(area=self.area)

        with patch.dict(os.environ, TEST_ENV), self.patched_post() as post:
            result = optimized_tools.search_nearby_places(request)

        self.assertIsInstance(result, dict)
        field_mask = post.call_args.kwargs["headers"]["X-Goog-FieldMask"]
        self.assertEqual(field_mask, optimized_tools.NEARBY_SEARCH_PRO_FIELD_MASK)
        self.assertNotIn("rating", field_mask)
        self.assertEqual(result["requested_field_mask"], field_mask)

    def test_text_search_can_use_free_ids_only_fields(self):
        request = optimized_tools.TextPlacesSearchRequest(
            text_query="Paddington Station",
            result_detail="ids_only",
        )

        with patch.dict(os.environ, TEST_ENV), self.patched_post(
            {"places": [{"id": "place-id"}]}
        ) as post:
            result = optimized_tools.search_places_by_text(request)

        self.assertEqual(result["places"][0]["id"], "place-id")
        self.assertEqual(
            post.call_args.kwargs["headers"]["X-Goog-FieldMask"],
            optimized_tools.TEXT_SEARCH_IDS_ONLY_FIELD_MASK,
        )

    def test_text_search_defaults_to_pro_fields(self):
        request = optimized_tools.TextPlacesSearchRequest(
            text_query="supermarket near Paddington",
        )

        with patch.dict(os.environ, TEST_ENV), self.patched_post() as post:
            result = optimized_tools.search_places_by_text(request)

        self.assertIsInstance(result, dict)
        field_mask = post.call_args.kwargs["headers"]["X-Goog-FieldMask"]
        self.assertEqual(field_mask, optimized_tools.TEXT_SEARCH_PRO_FIELD_MASK)
        self.assertNotIn("rating", field_mask)

    def test_place_details_sends_the_field_mask_for_each_detail_level(self):
        expected_masks = {
            "essentials": optimized_tools.PLACE_DETAILS_ESSENTIALS_FIELD_MASK,
            "pro": optimized_tools.PLACE_DETAILS_PRO_FIELD_MASK,
        }

        for detail_level, expected_mask in expected_masks.items():
            with self.subTest(detail_level=detail_level):
                request = optimized_tools.PlaceDetailsRequest(
                    place_id="place-id",
                    detail_level=detail_level,
                )

                with patch.dict(os.environ, TEST_ENV), self.patched_urlopen(
                    {"id": "place-id"}
                ) as urlopen:
                    result = optimized_tools.get_place_details(request)

                self.assertIsInstance(result, dict)
                headers = sent_headers(urlopen.call_args.args[0])
                self.assertEqual(headers["x-goog-fieldmask"], expected_mask)
                self.assertNotIn("rating", headers["x-goog-fieldmask"])
                self.assertNotIn("websiteUri", headers["x-goog-fieldmask"])

    def test_route_request_rejects_traffic_aware_time_controls(self):
        rejected_requests = [
            {
                "origin": "51.5074,-0.1278",
                "destination": "51.5154,-0.1410",
                "departure_time_unix": 2_000_000_000,
            },
            {
                "origin": "51.5074,-0.1278",
                "destination": "51.5154,-0.1410",
                "arrival_time_unix": 2_000_000_000,
            },
        ]

        for request_data in rejected_requests:
            with self.subTest(request_data=request_data):
                with self.assertRaises(ValidationError):
                    optimized_tools.DirectionsRequest(**request_data)

    def test_route_request_never_sends_time_parameters_to_google(self):
        request = optimized_tools.DirectionsRequest(
            origin="51.5074,-0.1278",
            destination="51.5154,-0.1410",
            mode="walking",
        )

        with patch.dict(os.environ, TEST_ENV), patch.object(
            optimized_tools.GoogleMapsClient,
            "_get",
            return_value={"status": "OK", "routes": []},
        ) as get:
            result = optimized_tools.get_route_directions(request)

        self.assertIsInstance(result, dict)
        params = get.call_args.args[1]
        self.assertNotIn("departure_time", params)
        self.assertNotIn("arrival_time", params)

    def test_route_request_rejects_more_than_ten_waypoints(self):
        with self.assertRaises(ValidationError):
            optimized_tools.DirectionsRequest(
                origin="London",
                destination="Manchester",
                waypoints=[f"waypoint-{index}" for index in range(11)],
            )

    def test_route_request_rejects_advanced_location_modifiers(self):
        advanced_requests = [
            {
                "origin": "side_of_road:51.5074,-0.1278",
                "destination": "Manchester",
            },
            {
                "origin": "London",
                "destination": "heading:90:51.5154,-0.1410",
            },
            {
                "origin": "London",
                "destination": "Manchester",
                "waypoints": ["optimize:true", "Birmingham"],
            },
        ]

        for request_data in advanced_requests:
            with self.subTest(request_data=request_data):
                with self.assertRaises(ValidationError):
                    optimized_tools.DirectionsRequest(**request_data)

    def test_transit_options_require_transit_mode(self):
        with self.assertRaises(ValidationError):
            optimized_tools.DirectionsRequest(
                origin="London",
                destination="Manchester",
                mode="driving",
                transit_modes=["rail"],
            )

        request = optimized_tools.DirectionsRequest(
            origin="London",
            destination="Manchester",
            mode="transit",
            transit_modes=["rail"],
        )
        self.assertEqual(request.transit_modes, ["rail"])


if __name__ == "__main__":
    unittest.main()
