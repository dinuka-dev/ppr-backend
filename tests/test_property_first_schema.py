import os
import unittest
import uuid

import psycopg2
from psycopg2.extras import Json

from matching_criteria import CRITERION_SCORE_FIELDS
from property_first.configuration import derive_equal_weight_configuration
from property_first.database import claim_next_property_first_run
from tests.test_property_first_database import suggested_matching_configuration
from utils.db import db_connection


RUN_DATABASE_CONTRACT_TESTS = (
    os.getenv("RUN_PROPERTY_FIRST_DATABASE_CONTRACT_TESTS") == "1"
)


@unittest.skipUnless(
    RUN_DATABASE_CONTRACT_TESTS,
    "set RUN_PROPERTY_FIRST_DATABASE_CONTRACT_TESTS=1 to test the live schema",
)
class PropertyFirstSchemaContractTests(unittest.TestCase):
    def setUp(self):
        self.connection = db_connection()
        self.cursor = self.connection.cursor()
        unique_suffix = uuid.uuid4().hex

        self.cursor.execute(
            "INSERT INTO properties_batches (name) VALUES (%s) RETURNING id;",
            (f"property-first-contract-{unique_suffix}",),
        )
        self.batch_id = self.cursor.fetchone()[0]
        self.cursor.execute(
            """
            INSERT INTO properties (
                source, listing_id, batch_id, normalized, raw_data
            )
            VALUES (%s, %s, %s, true, '{}'::jsonb)
            RETURNING id;
            """,
            ("contract-test", unique_suffix, self.batch_id),
        )
        self.property_id = self.cursor.fetchone()[0]
        self.requirement_ids = [self._insert_requirement() for _ in range(3)]
        self.snapshot = derive_equal_weight_configuration(
            suggested_matching_configuration()
        ).model_dump(mode="json")

    def tearDown(self):
        self.connection.rollback()
        self.cursor.close()
        self.connection.close()

    def _insert_requirement(self):
        self.cursor.execute(
            """
            INSERT INTO requirements (
                normalized,
                raw_data,
                normalized_location,
                normalized_size_and_use,
                suggested_matching_configuration
            )
            VALUES (true, '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, %s)
            RETURNING id;
            """,
            (Json(suggested_matching_configuration()),),
        )
        return self.cursor.fetchone()[0]

    def _insert_run(self, total=1, name=None):
        self.cursor.execute(
            """
            INSERT INTO property_first_runs (
                property_id, name, progress_total
            )
            VALUES (%s, %s, %s)
            RETURNING id;
            """,
            (self.property_id, name, total),
        )
        return self.cursor.fetchone()[0]

    def _insert_result(self, run_id, requirement_id, status="pending"):
        self.cursor.execute(
            """
            INSERT INTO property_first_results (
                run_id,
                property_id,
                requirement_id,
                matching_configuration_snapshot,
                result_status
            )
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id;
            """,
            (
                run_id,
                self.property_id,
                requirement_id,
                Json(self.snapshot),
                status,
            ),
        )
        return self.cursor.fetchone()[0]

    def _expect_constraint_violation(self, error_type, statement, values):
        self.cursor.execute("SAVEPOINT expected_contract_failure;")
        with self.assertRaises(error_type):
            self.cursor.execute(statement, values)
        self.cursor.execute("ROLLBACK TO SAVEPOINT expected_contract_failure;")

    def test_statuses_progress_and_duplicate_requirements_are_constrained(self):
        self._expect_constraint_violation(
            psycopg2.errors.CheckViolation,
            """
            INSERT INTO property_first_runs (
                property_id, status, progress_total
            ) VALUES (%s, 'cancelled', 1);
            """,
            (self.property_id,),
        )
        self._expect_constraint_violation(
            psycopg2.errors.CheckViolation,
            """
            INSERT INTO property_first_runs (
                property_id, progress_done, progress_total
            ) VALUES (%s, 2, 1);
            """,
            (self.property_id,),
        )

        run_id = self._insert_run()
        self._insert_result(run_id, self.requirement_ids[0])
        self._expect_constraint_violation(
            psycopg2.errors.UniqueViolation,
            """
            INSERT INTO property_first_results (
                run_id,
                property_id,
                requirement_id,
                matching_configuration_snapshot
            ) VALUES (%s, %s, %s, %s);
            """,
            (
                run_id,
                self.property_id,
                self.requirement_ids[0],
                Json(self.snapshot),
            ),
        )
        self._expect_constraint_violation(
            psycopg2.errors.CheckViolation,
            """
            INSERT INTO property_first_results (
                run_id,
                property_id,
                requirement_id,
                matching_configuration_snapshot,
                result_status
            ) VALUES (%s, %s, %s, %s, 'cancelled');
            """,
            (
                run_id,
                self.property_id,
                self.requirement_ids[1],
                Json(self.snapshot),
            ),
        )

    def test_multiple_runs_for_the_same_property_are_allowed(self):
        first_run_id = self._insert_run()
        second_run_id = self._insert_run()

        self.assertNotEqual(first_run_id, second_run_id)
        self.cursor.execute(
            """
            SELECT count(*)
            FROM property_first_runs
            WHERE property_id = %s;
            """,
            (self.property_id,),
        )
        self.assertEqual(self.cursor.fetchone()[0], 2)

    def test_run_name_is_nullable_and_not_copied_to_results(self):
        named_run_id = self._insert_run(name="Bristol August sweep")
        unnamed_run_id = self._insert_run()
        named_result_id = self._insert_result(
            named_run_id,
            self.requirement_ids[0],
        )

        self.cursor.execute(
            """
            SELECT id, name
            FROM property_first_runs
            WHERE id = ANY(%s)
            ORDER BY id;
            """,
            ([named_run_id, unnamed_run_id],),
        )
        self.assertEqual(
            self.cursor.fetchall(),
            [
                (named_run_id, "Bristol August sweep"),
                (unnamed_run_id, None),
            ],
        )

        self.cursor.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'property_first_results'
              AND column_name = 'name';
            """
        )
        self.assertEqual(self.cursor.fetchall(), [])
        self.cursor.execute(
            """
            SELECT matching_configuration_snapshot
            FROM property_first_results
            WHERE id = %s;
            """,
            (named_result_id,),
        )
        self.assertNotIn("name", self.cursor.fetchone()[0])

    def test_scheduling_prefers_oldest_running_then_oldest_pending_run(self):
        pending_run_id = self._insert_run()
        self._insert_result(pending_run_id, self.requirement_ids[0])
        oldest_running_run_id = self._insert_run(name="Named resumable run")
        oldest_running_result_id = self._insert_result(
            oldest_running_run_id,
            self.requirement_ids[0],
        )
        newest_running_run_id = self._insert_run()
        newest_running_result_id = self._insert_result(
            newest_running_run_id,
            self.requirement_ids[0],
        )
        self.cursor.execute(
            """
            UPDATE property_first_runs
            SET
                status = CASE
                    WHEN id = %s THEN 'pending'
                    ELSE 'running'
                END,
                created_at = CASE id
                    WHEN %s THEN '2026-07-01 09:00:00+00'::timestamptz
                    WHEN %s THEN '2026-07-01 10:00:00+00'::timestamptz
                    ELSE '2026-07-01 11:00:00+00'::timestamptz
                END
            WHERE id = ANY(%s);
            """,
            (
                pending_run_id,
                pending_run_id,
                oldest_running_run_id,
                [
                    pending_run_id,
                    oldest_running_run_id,
                    newest_running_run_id,
                ],
            ),
        )
        # The scheduling boundary uses its own connection, so publish only
        # this test's uniquely identified fixtures before polling.
        self.connection.commit()

        try:
            first_selected = claim_next_property_first_run()
            self.assertEqual(first_selected["id"], oldest_running_run_id)
            self.assertEqual(first_selected["name"], "Named resumable run")

            self.cursor.execute(
                """
                UPDATE property_first_results
                SET result_status = 'qualified'
                WHERE id = %s;
                UPDATE property_first_runs
                SET status = 'completed', progress_done = 1
                WHERE id = %s;
                """,
                (oldest_running_result_id, oldest_running_run_id),
            )
            self.connection.commit()

            second_selected = claim_next_property_first_run()
            self.assertEqual(second_selected["id"], newest_running_run_id)

            self.cursor.execute(
                """
                UPDATE property_first_results
                SET result_status = 'qualified'
                WHERE id = %s;
                UPDATE property_first_runs
                SET status = 'completed', progress_done = 1
                WHERE id = %s;
                """,
                (newest_running_result_id, newest_running_run_id),
            )
            self.connection.commit()

            third_selected = claim_next_property_first_run()
            self.assertEqual(third_selected["id"], pending_run_id)
            self.assertEqual(third_selected["status"], "running")
            self.assertIsNone(third_selected["name"])
        finally:
            self.cursor.execute(
                "DELETE FROM properties WHERE id = %s;",
                (self.property_id,),
            )
            self.cursor.execute(
                "DELETE FROM requirements WHERE id = ANY(%s);",
                (self.requirement_ids,),
            )
            self.cursor.execute(
                "DELETE FROM properties_batches WHERE id = %s;",
                (self.batch_id,),
            )
            self.connection.commit()

    def test_result_has_every_explicit_score_and_confidence_column(self):
        expected_columns = {
            column
            for score_column in CRITERION_SCORE_FIELDS.values()
            for column in (score_column, f"{score_column}_confidence")
        }
        self.cursor.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'property_first_results';
            """
        )
        actual_columns = {row[0] for row in self.cursor.fetchall()}

        self.assertEqual(expected_columns, actual_columns & expected_columns)

    def test_qualified_view_hides_every_other_outcome(self):
        run_id = self._insert_run(total=2)
        qualified_id = self._insert_result(
            run_id,
            self.requirement_ids[0],
            status="qualified",
        )
        self._insert_result(run_id, self.requirement_ids[1], status="pending")

        self.cursor.execute(
            """
            SELECT id, result_status
            FROM qualified_property_first_results
            WHERE run_id = %s;
            """,
            (run_id,),
        )

        self.assertEqual(self.cursor.fetchall(), [(qualified_id, "qualified")])

    def test_workload_snapshot_is_frozen_and_requirement_delete_is_restricted(self):
        run_id = self._insert_run()
        result_id = self._insert_result(run_id, self.requirement_ids[0])
        changed_suggestion = suggested_matching_configuration()
        changed_suggestion["criteria"][0]["weight"] = 1
        self.cursor.execute(
            """
            UPDATE requirements
            SET suggested_matching_configuration = %s
            WHERE id = %s;
            """,
            (Json(changed_suggestion), self.requirement_ids[0]),
        )
        self.cursor.execute(
            """
            SELECT matching_configuration_snapshot
            FROM property_first_results
            WHERE id = %s;
            """,
            (result_id,),
        )
        self.assertEqual(self.cursor.fetchone()[0], self.snapshot)

        changed_snapshot = dict(self.snapshot)
        changed_snapshot["version"] = 99
        self._expect_constraint_violation(
            psycopg2.errors.RaiseException,
            """
            UPDATE property_first_results
            SET matching_configuration_snapshot = %s
            WHERE id = %s;
            """,
            (Json(changed_snapshot), result_id),
        )
        self._expect_constraint_violation(
            psycopg2.errors.RestrictViolation,
            "DELETE FROM requirements WHERE id = %s;",
            (self.requirement_ids[0],),
        )

    def test_run_and_property_deletion_cascade_through_results(self):
        run_id = self._insert_run()
        result_id = self._insert_result(run_id, self.requirement_ids[0])
        self.cursor.execute(
            "DELETE FROM property_first_runs WHERE id = %s;",
            (run_id,),
        )
        self.cursor.execute(
            "SELECT count(*) FROM property_first_results WHERE id = %s;",
            (result_id,),
        )
        self.assertEqual(self.cursor.fetchone()[0], 0)

        run_id = self._insert_run()
        result_id = self._insert_result(run_id, self.requirement_ids[1])
        self.cursor.execute(
            "DELETE FROM properties WHERE id = %s;",
            (self.property_id,),
        )
        self.cursor.execute(
            "SELECT count(*) FROM property_first_runs WHERE id = %s;",
            (run_id,),
        )
        self.assertEqual(self.cursor.fetchone()[0], 0)
        self.cursor.execute(
            "SELECT count(*) FROM property_first_results WHERE id = %s;",
            (result_id,),
        )
        self.assertEqual(self.cursor.fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
