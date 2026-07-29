import unittest
from unittest.mock import patch

from pydantic import ValidationError

from scoring import scoring_tools_optimized as optimized_tools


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

    def test_nearby_search_ignores_an_enterprise_field_override(self):
        request = optimized_tools.NearbyPlacesSearchRequest(
            area=self.area,
            field_mask="places.rating,places.userRatingCount",
        )

        with patch.object(
            optimized_tools.original_tools,
            "search_nearby_places",
            return_value={"places": []},
        ) as original_search:
            result = optimized_tools.search_nearby_places(request)

        self.assertEqual(result, {"places": []})
        forwarded_request = original_search.call_args.args[0]
        self.assertEqual(
            forwarded_request.field_mask,
            optimized_tools.NEARBY_SEARCH_PRO_FIELD_MASK,
        )
        self.assertNotIn("rating", forwarded_request.field_mask)

    def test_text_search_can_use_free_ids_only_fields(self):
        request = optimized_tools.TextPlacesSearchRequest(
            text_query="Paddington Station",
            result_detail="ids_only",
        )

        with patch.object(
            optimized_tools.original_tools,
            "search_places_by_text",
            return_value={"places": [{"id": "place-id"}]},
        ) as original_search:
            result = optimized_tools.search_places_by_text(request)

        self.assertEqual(result["places"][0]["id"], "place-id")
        forwarded_request = original_search.call_args.args[0]
        self.assertEqual(
            forwarded_request.field_mask,
            optimized_tools.TEXT_SEARCH_IDS_ONLY_FIELD_MASK,
        )

    def test_text_search_defaults_to_pro_fields(self):
        request = optimized_tools.TextPlacesSearchRequest(
            text_query="supermarket near Paddington",
        )

        with patch.object(
            optimized_tools.original_tools,
            "search_places_by_text",
            return_value={"places": []},
        ) as original_search:
            optimized_tools.search_places_by_text(request)

        forwarded_request = original_search.call_args.args[0]
        self.assertEqual(
            forwarded_request.field_mask,
            optimized_tools.TEXT_SEARCH_PRO_FIELD_MASK,
        )
        self.assertNotIn("rating", forwarded_request.field_mask)

    def test_place_details_can_use_essentials_fields(self):
        request = optimized_tools.PlaceDetailsRequest(
            place_id="place-id",
            detail_level="essentials",
        )

        with patch.object(
            optimized_tools.original_tools,
            "get_place_details",
            return_value={"place": {"id": "place-id"}},
        ) as original_details:
            optimized_tools.get_place_details(request)

        forwarded_request = original_details.call_args.args[0]
        self.assertEqual(
            forwarded_request.field_mask,
            optimized_tools.PLACE_DETAILS_ESSENTIALS_FIELD_MASK,
        )

    def test_place_details_defaults_to_pro_and_blocks_enterprise_fields(self):
        request = optimized_tools.PlaceDetailsRequest(
            place_id="place-id",
            field_mask="rating,userRatingCount,websiteUri",
        )

        with patch.object(
            optimized_tools.original_tools,
            "get_place_details",
            return_value={"place": {"id": "place-id"}},
        ) as original_details:
            optimized_tools.get_place_details(request)

        forwarded_request = original_details.call_args.args[0]
        self.assertEqual(
            forwarded_request.field_mask,
            optimized_tools.PLACE_DETAILS_PRO_FIELD_MASK,
        )
        self.assertNotIn("rating", forwarded_request.field_mask)
        self.assertNotIn("websiteUri", forwarded_request.field_mask)

    def test_route_request_strips_hidden_time_controls(self):
        request = optimized_tools.DirectionsRequest(
            origin="51.5074,-0.1278",
            destination="51.5154,-0.1410",
            departure_time_unix=2_000_000_000,
        )

        with patch.object(
            optimized_tools.original_tools,
            "get_route_directions",
            return_value={"routes": []},
        ) as original_directions:
            optimized_tools.get_route_directions(request)

        forwarded_request = original_directions.call_args.args[0]
        self.assertIsNone(forwarded_request.departure_time_unix)
        self.assertIsNone(forwarded_request.arrival_time_unix)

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


if __name__ == "__main__":
    unittest.main()
