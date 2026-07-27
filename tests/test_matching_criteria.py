import unittest

from matching_criteria import (
    ALL_CRITERIA,
    CRITERION_SCORE_FIELDS,
    UNIVERSAL_CRITERIA,
)


EXPECTED_CRITERION_SCORE_FIELDS = {
    "locality": "locality_fit_score",
    "micro_location": "micro_location_fit_score",
    "transport": "transport_proximity_fit_score",
    "demand": "demand_signal_fit_score",
    "property_size": "property_size_fit_score",
    "outside_space": "outside_space_fit_score",
    "site_footprint": "site_footprint_fit_score",
    "parking": "parking_space_fit_score",
    "building_type": "building_type_fit_score",
    "use_class": "use_class_fit_score",
    "planning_restrictions": "planning_restriction_fit_score",
    "current_use": "current_use_fit_score",
    "occupational_status": "occupational_status_fit_score",
    "conversion_complexity": "conversion_complexity_fit_score",
}


class MatchingCriteriaTests(unittest.TestCase):
    def test_all_fourteen_criteria_map_to_one_unique_score_field(self):
        self.assertEqual(len(ALL_CRITERIA), 14)
        self.assertEqual(len(set(ALL_CRITERIA)), 14)
        self.assertEqual(CRITERION_SCORE_FIELDS, EXPECTED_CRITERION_SCORE_FIELDS)
        self.assertEqual(set(CRITERION_SCORE_FIELDS), set(ALL_CRITERIA))
        self.assertEqual(len(set(CRITERION_SCORE_FIELDS.values())), 14)

    def test_universal_criteria_are_the_first_five_canonical_criteria(self):
        self.assertEqual(UNIVERSAL_CRITERIA, ALL_CRITERIA[:5])


if __name__ == "__main__":
    unittest.main()
