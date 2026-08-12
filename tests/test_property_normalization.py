import unittest
from copy import deepcopy
from unittest.mock import patch

import normalize


def legacy_property() -> dict:
    return {
        "address_1": "Unit 5 Kinetica",
        "address_2": "13 Ramsgate Street",
        "address_3": "London",
        "coord_source": None,
        "description": "A modern freehold industrial unit.",
        "latitude": None,
        "listing_price": 1_250_000,
        "longitude": None,
        "parking": "SG",
        "postcode": "E8 2FB",
        "property_size_sqft": 3_358,
        "sector": " Industrial ",
        "source": None,
        "status": "available",
        "subsector": "Light Industrial",
        "trans_type": "Freehold",
        "website_url": (
            " https://www.rightmove.co.uk/properties/164227544"
            "#/?channel=COM_BUY "
        ),
    }


def canonical_property() -> dict:
    return {
        "source": "rightmove",
        "source_listing_id": "canonical-listing-42",
        "listing_url": "https://www.rightmove.co.uk/properties/url-derived-999",
        "observed_at": "2026-08-12T14:30:00Z",
        "status": "available",
        "listed_at": "2026-08-01T09:00:00Z",
        "source_updated_at": "2026-08-11T17:00:00Z",
        "address": "10 Canonical Street, London",
        "postcode": "EC1A 1BB",
        "local_authority": "City of London",
        "region": "London",
        "latitude": 51.5155,
        "longitude": -0.0922,
        "sector": " Retail Warehouses ",
        "sub_sector": "Shopping Centre",
        "property_type": "Retail property",
        "transaction_type": "lease",
        "tenure": "leasehold",
        "price": 1_250_000,
        "price_qualifier": "Guide price",
        "property_size_sqft": 5_400,
        "site_area_acres": 0.2,
        "parking_spaces": 2,
        "parking_description": "Two secure spaces",
        "description": "A fully canonical listing.",
        "key_features": ["Lift", "Reception"],
        "image_url": "https://media.rightmove.co.uk/listing.jpg",
    }


class PropertyNormalizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_property_completes_public_worker_cycle_unchanged(self):
        raw_data = legacy_property()
        unchanged_raw_data = deepcopy(raw_data)
        properties = [{"id": "property-1", "raw_data": raw_data}]
        geocoding_result = (
            (51.5432, -0.0412),
            "gmap",
            "Unit 5 Kinetica, 13 Ramsgate Street, London E8 2FB, UK",
            ["geocode_quality_low"],
        )

        with (
            patch(
                "normalize.get_properties_for_normalization",
                return_value=properties,
            ),
            patch(
                "normalize.property_geocoding",
                return_value=geocoding_result,
            ) as property_geocoding,
            patch("normalize.update_property", return_value=True) as update_property,
        ):
            await normalize.normalize_properties()

        self.assertEqual(properties, [])
        self.assertEqual(raw_data, unchanged_raw_data)
        property_geocoding.assert_called_once_with(
            "Unit 5 Kinetica, 13 Ramsgate Street, London",
            None,
            None,
            None,
        )
        update_property.assert_called_once_with(
            "property-1",
            update_data={
                "normalized": True,
                "source": "rightmove",
                "listing_id": "164227544",
                "transaction_type": "buy",
                "tenure": "freehold",
                "full_address": (
                    "Unit 5 Kinetica, 13 Ramsgate Street, London"
                ),
                "postal_code": "E8 2FB",
                "sector": "industrial",
                "sub_sector": "light_industrial",
                "price": 1_250_000,
                "property_size_sqft": 3_358,
                "parking": "SG",
                "latitude": 51.5432,
                "longitude": -0.0412,
                "status": "available",
                "website_url": (
                    "https://www.rightmove.co.uk/properties/164227544"
                ),
                "normalized_data": {
                    "transaction_type": "buy",
                    "tenure": "freehold",
                    "address_fields": [
                        "Unit 5 Kinetica",
                        "13 Ramsgate Street",
                        "London",
                    ],
                    "full_address": (
                        "Unit 5 Kinetica, 13 Ramsgate Street, London"
                    ),
                    "postal_code": "E8 2FB",
                    "sector": "industrial",
                    "sub_sector": "light_industrial",
                    "price": 1_250_000,
                    "property_size_sqft": 3_358,
                    "parking": "SG",
                    "website_url": (
                        "https://www.rightmove.co.uk/properties/164227544"
                    ),
                    "coord_source": "gmap",
                    "coordinates": (51.5432, -0.0412),
                    "address_component": (
                        "Unit 5 Kinetica, 13 Ramsgate Street, London E8 2FB, UK"
                    ),
                },
                "quality_flags": ["geocode_quality_low"],
            },
        )

    async def test_nullable_legacy_text_never_reaches_unsafe_operations(self):
        raw_data = {
            **legacy_property(),
            "address_1": None,
            "address_2": None,
            "address_3": None,
            "coord_source": None,
            "description": None,
            "postcode": None,
            "sector": None,
            "source": None,
            "subsector": None,
            "trans_type": None,
            "website_url": None,
        }
        properties = [{"id": "property-2", "raw_data": raw_data}]

        with (
            patch(
                "normalize.get_properties_for_normalization",
                return_value=properties,
            ),
            patch(
                "normalize.property_geocoding",
                return_value=(None, None, None, ["geocode_not_available"]),
            ) as property_geocoding,
            patch("normalize.update_property", return_value=True) as update_property,
        ):
            await normalize.normalize_properties()

        property_geocoding.assert_called_once_with("", None, None, None)
        saved_payload = update_property.call_args.kwargs["update_data"]
        self.assertTrue(saved_payload["normalized"])
        self.assertEqual(saved_payload["source"], "unknown")
        self.assertIsNone(saved_payload["listing_id"])
        self.assertIsNone(saved_payload["website_url"])
        self.assertIsNone(saved_payload["sector"])
        self.assertIsNone(saved_payload["sub_sector"])
        self.assertEqual(
            saved_payload["quality_flags"],
            [
                "unknown_tenure",
                "missing_postal_code",
                "incomplete_address",
                "missing_description",
                "geocode_not_available",
            ],
        )

    async def test_complete_canonical_property_uses_source_coordinates(self):
        raw_data = canonical_property()
        unchanged_raw_data = deepcopy(raw_data)
        saved_property = {
            "id": "canonical-property-1",
            "normalized": False,
            "raw_data": raw_data,
        }
        pending_properties = [saved_property]

        def save_property(property_id: str, update_data: dict) -> bool:
            self.assertEqual(property_id, saved_property["id"])
            saved_property.update(update_data)
            return True

        with (
            patch(
                "normalize.get_properties_for_normalization",
                return_value=pending_properties,
            ),
            patch("normalize.property_geocoding") as property_geocoding,
            patch("normalize.update_property", side_effect=save_property),
        ):
            await normalize.normalize_properties()

        self.assertEqual(pending_properties, [])
        self.assertEqual(saved_property["raw_data"], unchanged_raw_data)
        self.assertTrue(saved_property["normalized"])
        property_geocoding.assert_not_called()
        self.assertEqual(
            {
                key: saved_property[key]
                for key in (
                    "source",
                    "listing_id",
                    "transaction_type",
                    "tenure",
                    "full_address",
                    "postal_code",
                    "sector",
                    "sub_sector",
                    "price",
                    "property_size_sqft",
                    "parking",
                    "latitude",
                    "longitude",
                    "status",
                    "website_url",
                    "quality_flags",
                )
            },
            {
                "source": "rightmove",
                "listing_id": "canonical-listing-42",
                "transaction_type": "lease",
                "tenure": "leasehold",
                "full_address": "10 Canonical Street, London",
                "postal_code": "EC1A 1BB",
                "sector": "retail_warehouses",
                "sub_sector": "shopping_centre",
                "price": 1_250_000,
                "property_size_sqft": 5_400,
                "parking": "2 spaces — Two secure spaces",
                "latitude": 51.5155,
                "longitude": -0.0922,
                "status": "available",
                "website_url": (
                    "https://www.rightmove.co.uk/properties/url-derived-999"
                ),
                "quality_flags": [],
            },
        )
        self.assertEqual(
            saved_property["normalized_data"],
            {
                "transaction_type": "lease",
                "tenure": "leasehold",
                "address_fields": ["10 Canonical Street, London"],
                "full_address": "10 Canonical Street, London",
                "postal_code": "EC1A 1BB",
                "sector": "retail_warehouses",
                "sub_sector": "shopping_centre",
                "price": 1_250_000,
                "property_size_sqft": 5_400,
                "parking": "2 spaces — Two secure spaces",
                "website_url": (
                    "https://www.rightmove.co.uk/properties/url-derived-999"
                ),
                "coord_source": "listing_page",
                "coordinates": (51.5155, -0.0922),
                "address_component": None,
            },
        )

        for retained_field in (
            "observed_at",
            "listed_at",
            "source_updated_at",
            "property_type",
            "site_area_acres",
            "parking_spaces",
            "parking_description",
            "description",
            "key_features",
            "image_url",
            "local_authority",
            "region",
        ):
            self.assertEqual(
                saved_property["raw_data"][retained_field],
                unchanged_raw_data[retained_field],
            )

    async def test_complete_canonical_property_geocodes_when_coordinates_absent(self):
        raw_data = {
            **canonical_property(),
            "latitude": None,
            "longitude": None,
        }
        saved_property = {
            "id": "canonical-property-2",
            "normalized": False,
            "raw_data": raw_data,
        }
        pending_properties = [saved_property]
        geocoding_result = (
            (51.5014, -0.1419),
            "gmap",
            "10 Canonical Street, London EC1A 1BB, UK",
            ["geocode_quality_low"],
        )

        def save_property(property_id: str, update_data: dict) -> bool:
            self.assertEqual(property_id, saved_property["id"])
            saved_property.update(update_data)
            return True

        with (
            patch(
                "normalize.get_properties_for_normalization",
                return_value=pending_properties,
            ),
            patch(
                "normalize.property_geocoding",
                return_value=geocoding_result,
            ) as property_geocoding,
            patch("normalize.update_property", side_effect=save_property),
        ):
            await normalize.normalize_properties()

        property_geocoding.assert_called_once_with(
            "10 Canonical Street, London",
            None,
            None,
            None,
        )
        self.assertTrue(saved_property["normalized"])
        self.assertEqual(saved_property["latitude"], 51.5014)
        self.assertEqual(saved_property["longitude"], -0.1419)
        self.assertEqual(
            saved_property["normalized_data"]["coordinates"],
            (51.5014, -0.1419),
        )
        self.assertEqual(saved_property["normalized_data"]["coord_source"], "gmap")
        self.assertEqual(
            saved_property["normalized_data"]["address_component"],
            "10 Canonical Street, London EC1A 1BB, UK",
        )
        self.assertEqual(saved_property["quality_flags"], ["geocode_quality_low"])

    async def test_incomplete_non_available_canonical_properties_finish_normally(self):
        nullable_fields = {
            "address": None,
            "postcode": None,
            "local_authority": None,
            "region": None,
            "latitude": None,
            "longitude": None,
            "sector": None,
            "sub_sector": None,
            "property_type": None,
            "transaction_type": "unknown",
            "tenure": "unknown",
            "price": None,
            "price_qualifier": None,
            "property_size_sqft": None,
            "site_area_acres": None,
            "parking_spaces": None,
            "parking_description": None,
            "description": None,
            "key_features": [],
            "image_url": None,
        }
        statuses = ("under_offer", "unavailable", "unknown")
        saved_properties = [
            {
                "id": f"canonical-{status}",
                "normalized": False,
                "raw_data": {
                    **canonical_property(),
                    **nullable_fields,
                    "source_listing_id": f"listing-{status}",
                    "status": status,
                },
            }
            for status in statuses
        ]
        pending_properties = list(saved_properties)

        properties_by_id = {
            property_row["id"]: property_row for property_row in saved_properties
        }

        def save_property(property_id: str, update_data: dict) -> bool:
            properties_by_id[property_id].update(update_data)
            return True

        with (
            patch(
                "normalize.get_properties_for_normalization",
                return_value=pending_properties,
            ),
            patch("normalize.property_geocoding") as property_geocoding,
            patch("normalize.update_property", side_effect=save_property),
        ):
            await normalize.normalize_properties()

        self.assertEqual(pending_properties, [])
        property_geocoding.assert_not_called()

        expected_quality_flags = [
            "unknown_tenure",
            "missing_postal_code",
            "missing_address",
            "missing_sector",
            "missing_sub_sector",
            "missing_property_size",
            "missing_description",
            "missing_coordinates",
        ]
        for status, saved_property in zip(statuses, saved_properties, strict=True):
            with self.subTest(status=status):
                self.assertTrue(saved_property["normalized"])
                self.assertEqual(saved_property["status"], status)
                self.assertEqual(saved_property["transaction_type"], "unknown")
                self.assertEqual(saved_property["tenure"], "unknown")
                self.assertEqual(saved_property["quality_flags"], expected_quality_flags)

                for field in (
                    "full_address",
                    "postal_code",
                    "sector",
                    "sub_sector",
                    "price",
                    "property_size_sqft",
                    "parking",
                    "latitude",
                    "longitude",
                ):
                    self.assertIsNone(saved_property[field])

                self.assertEqual(
                    saved_property["normalized_data"],
                    {
                        "transaction_type": "unknown",
                        "tenure": "unknown",
                        "address_fields": [],
                        "full_address": None,
                        "postal_code": None,
                        "sector": None,
                        "sub_sector": None,
                        "price": None,
                        "property_size_sqft": None,
                        "parking": None,
                        "website_url": (
                            "https://www.rightmove.co.uk/properties/url-derived-999"
                        ),
                        "coord_source": None,
                        "coordinates": None,
                        "address_component": None,
                    },
                )

    async def test_property_failure_does_not_block_queue_and_retries_next_cycle(self):
        stored_properties = [
            {
                "id": property_id,
                "normalized": False,
                "raw_data": {
                    **canonical_property(),
                    "source_listing_id": f"listing-{property_id}",
                    "address": address,
                    "latitude": None,
                    "longitude": None,
                },
            }
            for property_id, address in (
                ("property-before-failure", "1 First Street, London"),
                ("property-that-fails", "2 Failure Street, London"),
                ("property-after-failure", "3 Last Street, London"),
            )
        ]
        properties_by_id = {
            property_row["id"]: property_row for property_row in stored_properties
        }
        fetched_queues = [list(stored_properties), [stored_properties[1]]]
        attempts_by_address: dict[str, int] = {}
        secret_exception_text = "secret-token=do-not-log"

        def geocode_property(address, *_args):
            attempts_by_address[address] = attempts_by_address.get(address, 0) + 1
            if (
                address == "2 Failure Street, London"
                and attempts_by_address[address] == 1
            ):
                raise RuntimeError(secret_exception_text)

            return (
                (51.5, -0.1),
                "gmap",
                f"{address}, UK",
                [],
            )

        def save_property(property_id: str, update_data: dict) -> bool:
            properties_by_id[property_id].update(update_data)
            return True

        with (
            patch(
                "normalize.get_properties_for_normalization",
                side_effect=fetched_queues,
            ),
            patch(
                "normalize.property_geocoding",
                side_effect=geocode_property,
            ),
            patch(
                "normalize.update_property",
                side_effect=save_property,
            ) as update_property,
            patch("builtins.print") as print_message,
        ):
            await normalize.normalize_properties()

            self.assertEqual(
                attempts_by_address,
                {
                    "1 First Street, London": 1,
                    "2 Failure Street, London": 1,
                    "3 Last Street, London": 1,
                },
            )
            self.assertTrue(properties_by_id["property-before-failure"]["normalized"])
            self.assertFalse(properties_by_id["property-that-fails"]["normalized"])
            self.assertNotIn(
                "normalized_data",
                properties_by_id["property-that-fails"],
            )
            self.assertTrue(properties_by_id["property-after-failure"]["normalized"])
            self.assertEqual(
                [call.args[0] for call in update_property.call_args_list],
                ["property-before-failure", "property-after-failure"],
            )

            failure_messages = [
                call.args[0]
                for call in print_message.call_args_list
                if call.args and "Error normalizing property" in call.args[0]
            ]
            self.assertEqual(len(failure_messages), 1)
            self.assertIn("property-that-fails", failure_messages[0])
            self.assertNotIn(secret_exception_text, failure_messages[0])
            self.assertNotIn(str(stored_properties[1]["raw_data"]), failure_messages[0])

            await normalize.normalize_properties()

        self.assertEqual(attempts_by_address["2 Failure Street, London"], 2)
        self.assertTrue(properties_by_id["property-that-fails"]["normalized"])
        self.assertEqual(
            [call.args[0] for call in update_property.call_args_list],
            [
                "property-before-failure",
                "property-after-failure",
                "property-that-fails",
            ],
        )


if __name__ == "__main__":
    unittest.main()
