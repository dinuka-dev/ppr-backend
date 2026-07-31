import unittest

import main
from property_first.worker import poll_property_first_runs


class RecurringJobRegistrationTests(unittest.TestCase):
    def test_property_first_polling_is_one_additional_backend_job(self):
        jobs_by_name = dict(main.RECURRING_JOBS)

        self.assertEqual(len(main.RECURRING_JOBS), 5)
        self.assertIs(
            jobs_by_name["property_first_matching_job"],
            poll_property_first_runs,
        )


if __name__ == "__main__":
    unittest.main()
