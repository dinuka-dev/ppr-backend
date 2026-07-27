import unittest

from utils.utils import calculate_weighted_score


class WeightedRankingTests(unittest.TestCase):
    def test_existing_weighted_average_and_percentage_scale_are_preserved(self):
        property_scores = {
            "locality_fit_score": 8.0,
            "parking_space_fit_score": 6.0,
        }
        weights = {
            "locality_fit_score": 3.0,
            "parking_space_fit_score": 1.0,
        }

        score = calculate_weighted_score(property_scores, weights)

        self.assertEqual(score, 75.0)


if __name__ == "__main__":
    unittest.main()
