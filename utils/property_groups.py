"""Shared read semantics for grouped property listings."""

from typing import Any


TENURE_CONFLICT_SQL = """
    EXISTS (
        SELECT 1
        FROM properties AS tenure_member
        WHERE tenure_member.property_group_id = p.property_group_id
          AND tenure_member.tenure IS NOT NULL
          AND lower(btrim(tenure_member.tenure)) NOT IN (
              '', 'unknown', 'not specified', 'n/a'
          )
        HAVING count(DISTINCT lower(btrim(tenure_member.tenure))) > 1
    )
""".strip()


def apply_effective_group_values(property_row: dict[str, Any]) -> dict[str, Any]:
    """Return one property row with a known tenure conflict made explicit."""

    result = dict(property_row)
    tenure_conflict = bool(result.pop("tenure_conflict", False))

    if not tenure_conflict:
        return result

    result["tenure"] = "unknown"

    normalized_data = dict(result.get("normalized_data") or {})
    normalized_data["tenure"] = "unknown"
    result["normalized_data"] = normalized_data

    quality_flags = list(result.get("quality_flags") or [])
    if "tenure_conflict" not in quality_flags:
        quality_flags.append("tenure_conflict")
    result["quality_flags"] = quality_flags

    return result
