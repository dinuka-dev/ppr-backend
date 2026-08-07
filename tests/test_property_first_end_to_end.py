import os
import unittest
import uuid

from psycopg2.extras import Json

from property_first.database import (
    create_property_first_run,
    get_property_first_results,
    get_property_first_run,
)
from property_first.worker import process_property_first_run
from scoring.qualification import MatchResultStatus
from tests.test_property_first_database import (
    suggested_matching_configuration,
)
from tests.test_property_first_worker import scored_evaluation
from utils.db import db_connection


RUN_DATABASE_CONTRACT_TESTS = (
    os.getenv("RUN_PROPERTY_FIRST_DATABASE_CONTRACT_TESTS") == "1"
)


@unittest.skipUnless(
    RUN_DATABASE_CONTRACT_TESTS,
    "set RUN_PROPERTY_FIRST_DATABASE_CONTRACT_TESTS=1 to test the live schema",
)
class ControlledPropertyFirstEndToEndTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.connection = db_connection()
        self.cursor = self.connection.cursor()
        unique_suffix = uuid.uuid4().hex

        self.cursor.execute(
            "INSERT INTO properties_batches (name) VALUES (%s) RETURNING id;",
            (f"property-first-e2e-{unique_suffix}",),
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
            ("property-first-e2e", unique_suffix, self.batch_id),
        )
        self.property_id = self.cursor.fetchone()[0]
        self.requirement_ids = []
        for _ in range(2):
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
            self.requirement_ids.append(self.cursor.fetchone()[0])
        self.connection.commit()

    def tearDown(self):
        self.connection.rollback()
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
        self.cursor.close()
        self.connection.close()

    async def test_small_explicit_run_persists_terminal_outcomes_without_ai(self):
        run_id = create_property_first_run(
            str(self.property_id),
            [str(requirement_id) for requirement_id in self.requirement_ids],
            name="  Controlled named run  ",
        )

        async def controlled_evaluator(
            property_record,
            requirement_record,
            configuration,
        ):
            self.assertNotIn("name", property_record)
            self.assertFalse(hasattr(configuration, "name"))
            return scored_evaluation(
                str(requirement_record["id"]),
                MatchResultStatus.QUALIFIED,
                overall_score=84.0,
            )

        status = await process_property_first_run(
            run_id,
            pair_evaluator=controlled_evaluator,
        )

        persisted_run = get_property_first_run(run_id)
        persisted_results = get_property_first_results(run_id)

        self.assertEqual(status, "completed")
        self.assertEqual(persisted_run["name"], "Controlled named run")
        self.assertEqual(persisted_run["status"], "completed")
        self.assertEqual(persisted_run["progress_done"], 2)
        self.assertEqual(persisted_run["progress_total"], 2)
        self.assertEqual(len(persisted_results), 2)
        for persisted_result in persisted_results:
            self.assertNotIn("name", persisted_result)
            self.assertNotIn(
                "name",
                persisted_result["matching_configuration_snapshot"],
            )
        self.assertEqual(
            {result["result_status"] for result in persisted_results},
            {"qualified"},
        )
        self.assertEqual(
            {float(result["overall_score"]) for result in persisted_results},
            {84.0},
        )


if __name__ == "__main__":
    unittest.main()
