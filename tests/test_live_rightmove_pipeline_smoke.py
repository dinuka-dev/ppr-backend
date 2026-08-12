import unittest

from scripts.verify_live_rightmove_pipeline import (
    OPT_IN_VARIABLE,
    SmokeConfig,
    SmokeProofError,
    _verify_availability_gate,
    _verify_canonical_rows,
)


def canonical_property(
    *,
    listing_id: str = "167001234",
    status: str = "available",
) -> dict:
    listing_url = f"https://www.rightmove.co.uk/properties/{listing_id}"
    return {
        "id": f"property-{listing_id}",
        "source": "rightmove",
        "listing_id": listing_id,
        "status": status,
        "normalized": True,
        "full_address": "1 Example Street, London",
        "property_size_sqft": 5_000,
        "website_url": listing_url,
        "raw_data": {
            "source": "rightmove",
            "source_listing_id": listing_id,
            "listing_url": listing_url,
            "status": status,
        },
        "normalized_data": {"full_address": "1 Example Street, London"},
    }


class LiveRightmovePipelineSmokeTests(unittest.TestCase):
    def test_exact_opt_in_is_required_before_live_configuration(self):
        with self.assertRaisesRegex(SmokeProofError, OPT_IN_VARIABLE):
            SmokeConfig.from_environment({})

        with self.assertRaisesRegex(SmokeProofError, OPT_IN_VARIABLE):
            SmokeConfig.from_environment({OPT_IN_VARIABLE: "true"})

    def test_live_configuration_keeps_credentials_out_of_repr(self):
        config = SmokeConfig.from_environment(
            {
                OPT_IN_VARIABLE: "1",
                "RIGHTMOVE_SMOKE_SCRAPER_RUN_URL": (
                    "https://scraper.example/v1/scrapers/rightmove/run"
                ),
                "RIGHTMOVE_SMOKE_SCRAPER_API_TOKEN": "secret-scraper-token",
                "RIGHTMOVE_SMOKE_DATABASE_URL": (
                    "postgresql://secret-user:secret-password@database/ppr"
                ),
            }
        )

        rendered = repr(config)

        self.assertNotIn("secret-scraper-token", rendered)
        self.assertNotIn("secret-password", rendered)

    def test_canonical_rows_and_real_status_gate_cover_retained_statuses(self):
        properties = [
            canonical_property(status="available"),
            canonical_property(listing_id="167001235", status="under_offer"),
            canonical_property(listing_id="167001236", status="unavailable"),
            canonical_property(listing_id="167001237", status="unknown"),
        ]

        _verify_canonical_rows(properties)
        proof = _verify_availability_gate(properties)

        self.assertEqual(proof.available_passed_count, 1)
        self.assertEqual(proof.retained_non_available_count, 3)
        self.assertEqual(proof.retained_non_available_rejected_count, 3)

    def test_source_diagnostics_are_rejected_without_printing_them(self):
        property_row = canonical_property()
        property_row["raw_data"]["source_diagnostics"] = {"sensitive": "source detail"}

        with self.assertRaisesRegex(SmokeProofError, "source diagnostics"):
            _verify_canonical_rows([property_row])


if __name__ == "__main__":
    unittest.main()
