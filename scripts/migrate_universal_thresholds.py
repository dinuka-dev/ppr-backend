"""Align stored requirement suggestions with the current universal thresholds.

Requirements normalized before the universal thresholds were split by
verifiability stored every universal criterion at 8.0. This backfills the two
judgement criteria to their current defaults so existing requirements remain
usable by the property-first derivation boundary.

Safe to re-run: rows already at the target value are left unchanged.
"""

from __future__ import annotations

import sys

from dotenv import load_dotenv

load_dotenv("/Users/dinuka/Desktop/PPR/ppr-backend/.env")

import utils.db as db
from normalization.matching_configuration import UNIVERSAL_MANDATORY_THRESHOLDS

REALIGNED_CRITERIA = ("micro_location", "demand")

UPDATE_SQL = """
update public.requirements r
set suggested_matching_configuration = jsonb_set(
    r.suggested_matching_configuration,
    '{criteria}',
    (
        select jsonb_agg(
            case
                when elem->>'criterion' = any(%(criteria)s)
                     and elem->>'source' = 'universal_mandatory'
                then jsonb_set(
                    elem,
                    '{mandatory_threshold}',
                    to_jsonb((%(threshold)s)::numeric)
                )
                else elem
            end
            order by ord
        )
        from jsonb_array_elements(
            r.suggested_matching_configuration->'criteria'
        ) with ordinality as t(elem, ord)
    )
)
where r.normalized = true
  and r.suggested_matching_configuration is not null
"""


def main(apply_changes: bool) -> int:
    thresholds = {name: UNIVERSAL_MANDATORY_THRESHOLDS[name] for name in REALIGNED_CRITERIA}
    if len(set(thresholds.values())) != 1:
        raise SystemExit(f"expected one shared target threshold, got {thresholds}")
    target = int(next(iter(thresholds.values())))

    conn = db.db_connection()
    cursor = conn.cursor()
    cursor.execute(UPDATE_SQL, {"criteria": list(REALIGNED_CRITERIA), "threshold": target})
    updated = cursor.rowcount

    from property_first.configuration import derive_equal_weight_configuration

    cursor.execute(
        """select id, suggested_matching_configuration from public.requirements
           where normalized = true and suggested_matching_configuration is not null"""
    )
    accepted = rejected = 0
    for _requirement_id, configuration in cursor.fetchall():
        try:
            derive_equal_weight_configuration(configuration)
            accepted += 1
        except Exception:
            rejected += 1

    print(f"target threshold for {', '.join(REALIGNED_CRITERIA)}: {target}")
    print(f"rows touched: {updated}")
    print(f"post-change validation -> accepted: {accepted}  rejected: {rejected}")

    if rejected:
        conn.rollback()
        print("ROLLED BACK: some rows still fail validation.")
        return 1

    if apply_changes:
        conn.commit()
        print("COMMITTED.")
    else:
        conn.rollback()
        print("DRY RUN: rolled back, nothing written.")
    return 0


if __name__ == "__main__":
    sys.exit(main(apply_changes="--apply" in sys.argv))
