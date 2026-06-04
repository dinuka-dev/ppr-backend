# =====================================================================
# SYSTEM NAME: Property Matching Backend
# FILE NAME: db.py
# DESCRIPTION: Core Database Interface for PostgreSQL. Contains CRUD
#              operations, matching task queues, and data query APIs.
# =====================================================================

import os
import json
from typing import Any, Dict, Optional, List
from dotenv import load_dotenv
import psycopg2
from psycopg2.extras import Json, RealDictCursor, register_uuid, execute_values

# Load environment variables from .env
load_dotenv()


# =====================================================================
# SECTION 1: DATABASE CONNECTION MANAGEMENT
# =====================================================================

def db_connection():
    """
    Establish a connection to the PostgreSQL database.

    Returns:
        psycopg2.extensions.connection: An active PostgreSQL database connection.

    Raises:
        ValueError: If no database connection URL is configured.
        Exception: If the connection attempt fails.
    """
    DATABASE_URL = os.getenv("POSTGRESS_CONNECTION_URL") or os.getenv("DATABASE_URL")

    if not DATABASE_URL:
        raise ValueError("POSTGRESS_CONNECTION_URL or DATABASE_URL is missing from environment")

    try:
        conn = psycopg2.connect(DATABASE_URL)
        register_uuid(conn_or_curs=conn)
        return conn
    except Exception as error:
        print("Failed to connect to PostgreSQL")
        raise error


# =====================================================================
# SECTION 2: DATA INSERTION FUNCTIONS (PROPERTIES & REQUIREMENTS)
# =====================================================================

def insert_property(property_data: Dict[str, Any]) -> Optional[str]:
    """
    Insert or update a property record in the database.

    Expected input shape:
    {
        "source": "...",
        "listing_id": "...",
        "batch_id": 1,         # Optional, defaults to 1 for existing callers
        "normalized": True,    # Optional, defaults to True for this normalized insert path
        "raw_data": {...},
        "normalized_data": {...},
        "quality_flags": [...]
    }

    Returns:
        Optional[str]: The property UUID as a string.
    """
    conn = db_connection()

    # Extract primary parameters from the input payload
    raw_data = property_data.get("raw_data") or {}
    source = property_data.get("source")
    listing_id = property_data.get("listing_id")
    batch_id = property_data.get("batch_id") or raw_data.get("batch_id") or 1
    normalized = property_data.get("normalized", True)
    normalized_data = property_data.get("normalized_data") or {}
    quality_flags = property_data.get("quality_flags") or []

    # Input validation checks
    if not source:
        raise ValueError("Missing required field: source")

    if not listing_id:
        raise ValueError("Missing required field: listing_id")

    if isinstance(batch_id, str):
        batch_id = batch_id.strip()

    if batch_id in (None, ""):
        raise ValueError("Missing required field: batch_id")

    try:
        batch_id = int(batch_id)
    except (TypeError, ValueError):
        raise ValueError("batch_id must be an integer") from None

    # Extract fields from normalized_data dictionary
    transaction_type = normalized_data.get("transaction_type")
    tenure = normalized_data.get("tenure")
    full_address = normalized_data.get("full_address")
    postal_code = normalized_data.get("postal_code")
    sector = normalized_data.get("sector")
    sub_sector = normalized_data.get("sub_sector")
    price = normalized_data.get("price")
    property_size_sqft = normalized_data.get("property_size_sqft")
    parking = normalized_data.get("parking")
    website_url = normalized_data.get("website_url")

    # Coordinates are expected as [latitude, longitude]
    coordinates = normalized_data.get("coordinates") or []
    latitude = coordinates[0] if len(coordinates) >= 1 else raw_data.get("latitude")
    longitude = coordinates[1] if len(coordinates) >= 2 else raw_data.get("longitude")

    status = raw_data.get("status")

    # SQL query for insert with conflict handling (upsert within the same batch)
    sql = """
        INSERT INTO properties (
            source,
            listing_id,
            batch_id,
            normalized,
            transaction_type,
            tenure,
            full_address,
            postal_code,
            sector,
            sub_sector,
            price,
            property_size_sqft,
            parking,
            latitude,
            longitude,
            status,
            website_url,
            raw_data,
            normalized_data,
            quality_flags
        )
        VALUES (
            %(source)s,
            %(listing_id)s,
            %(batch_id)s,
            %(normalized)s,
            %(transaction_type)s,
            %(tenure)s,
            %(full_address)s,
            %(postal_code)s,
            %(sector)s,
            %(sub_sector)s,
            %(price)s,
            %(property_size_sqft)s,
            %(parking)s,
            %(latitude)s,
            %(longitude)s,
            %(status)s,
            %(website_url)s,
            %(raw_data)s,
            %(normalized_data)s,
            %(quality_flags)s
        )
        ON CONFLICT (source, listing_id, batch_id)
        DO UPDATE SET
            normalized = EXCLUDED.normalized,
            transaction_type = EXCLUDED.transaction_type,
            tenure = EXCLUDED.tenure,
            full_address = EXCLUDED.full_address,
            postal_code = EXCLUDED.postal_code,
            sector = EXCLUDED.sector,
            sub_sector = EXCLUDED.sub_sector,
            price = EXCLUDED.price,
            property_size_sqft = EXCLUDED.property_size_sqft,
            parking = EXCLUDED.parking,
            latitude = EXCLUDED.latitude,
            longitude = EXCLUDED.longitude,
            status = EXCLUDED.status,
            website_url = EXCLUDED.website_url,
            raw_data = EXCLUDED.raw_data,
            normalized_data = EXCLUDED.normalized_data,
            quality_flags = EXCLUDED.quality_flags,
            updated_at = now()
        RETURNING id;
    """

    values = {
        "source": source,
        "listing_id": listing_id,
        "batch_id": batch_id,
        "normalized": normalized,
        "transaction_type": transaction_type,
        "tenure": tenure,
        "full_address": full_address,
        "postal_code": postal_code,
        "sector": sector,
        "sub_sector": sub_sector,
        "price": price,
        "property_size_sqft": property_size_sqft,
        "parking": parking,
        "latitude": latitude,
        "longitude": longitude,
        "status": status,
        "website_url": website_url,
        "raw_data": Json(raw_data),
        "normalized_data": Json(normalized_data),
        "quality_flags": quality_flags,
    }

    try:
        with conn.cursor() as cur:
            cur.execute(sql, values)
            property_id = cur.fetchone()[0]
        conn.commit()
        return str(property_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_property(property_id: str, update_data: Dict[str, Any]) -> bool:
    conn = db_connection()

    if not property_id:
        raise ValueError("Missing required field: property_id")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT *
                FROM properties
                WHERE id = %s;
                """,
                (property_id,),
            )
            existing_row = cur.fetchone()

            if existing_row is None:
                conn.commit()
                return False

            raw_data = existing_row.get("raw_data") or {}

            normalized_data = update_data.get("normalized_data")
            if normalized_data is None:
                normalized_data = existing_row.get("normalized_data") or {}

            quality_flags = update_data.get("quality_flags")
            if quality_flags is None:
                quality_flags = existing_row.get("quality_flags") or []

            def resolve_field(field_name: str):
                if field_name in update_data:
                    return update_data[field_name]
                if field_name in normalized_data:
                    return normalized_data[field_name]
                return existing_row.get(field_name)

            if "normalized" in update_data:
                normalized = update_data["normalized"]
            elif update_data or normalized_data:
                normalized = True
            else:
                normalized = existing_row.get("normalized")

            source = resolve_field("source")
            listing_id = resolve_field("listing_id")
            transaction_type = resolve_field("transaction_type")
            tenure = resolve_field("tenure")
            full_address = resolve_field("full_address")
            postal_code = resolve_field("postal_code")
            sector = resolve_field("sector")
            sub_sector = resolve_field("sub_sector")
            price = resolve_field("price")
            property_size_sqft = resolve_field("property_size_sqft")
            parking = resolve_field("parking")
            status = resolve_field("status")
            website_url = resolve_field("website_url")

            coordinates = normalized_data.get("coordinates")

            if "latitude" in update_data:
                latitude = update_data["latitude"]
            elif coordinates is not None:
                latitude = coordinates[0] if len(coordinates) >= 1 else None
            elif existing_row.get("latitude") is not None:
                latitude = existing_row.get("latitude")
            else:
                latitude = raw_data.get("latitude")

            if "longitude" in update_data:
                longitude = update_data["longitude"]
            elif coordinates is not None:
                longitude = coordinates[1] if len(coordinates) >= 2 else None
            elif existing_row.get("longitude") is not None:
                longitude = existing_row.get("longitude")
            else:
                longitude = raw_data.get("longitude")

            sql = """
                UPDATE properties
                SET
                    source = %(source)s,
                    listing_id = %(listing_id)s,
                    normalized = %(normalized)s,
                    transaction_type = %(transaction_type)s,
                    tenure = %(tenure)s,
                    full_address = %(full_address)s,
                    postal_code = %(postal_code)s,
                    sector = %(sector)s,
                    sub_sector = %(sub_sector)s,
                    price = %(price)s,
                    property_size_sqft = %(property_size_sqft)s,
                    parking = %(parking)s,
                    latitude = %(latitude)s,
                    longitude = %(longitude)s,
                    status = %(status)s,
                    website_url = %(website_url)s,
                    normalized_data = %(normalized_data)s,
                    quality_flags = %(quality_flags)s,
                    updated_at = now()
                WHERE id = %(property_id)s
                RETURNING id;
            """

            values = {
                "property_id": property_id,
                "source": source,
                "listing_id": listing_id,
                "normalized": normalized,
                "transaction_type": transaction_type,
                "tenure": tenure,
                "full_address": full_address,
                "postal_code": postal_code,
                "sector": sector,
                "sub_sector": sub_sector,
                "price": price,
                "property_size_sqft": property_size_sqft,
                "parking": parking,
                "latitude": latitude,
                "longitude": longitude,
                "status": status,
                "website_url": website_url,
                "normalized_data": Json(normalized_data),
                "quality_flags": quality_flags,
            }

            cur.execute(sql, values)
            updated = cur.fetchone()

        conn.commit()
        return updated is not None
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def insert_requirement(requirement_data: Dict[str, Any]) -> Optional[str]:
    """
    Insert a requirement record.

    Expected input shape:
    {
        "normalized": True,  # Optional, defaults to True for this normalized insert path
        "normalized_location": {...},
        "normalized_size_and_use": {...},
        "raw_data": {...}
    }

    Returns:
        Optional[str]: The requirement UUID as a string.
    """
    conn = db_connection()

    normalized = requirement_data.get("normalized", True)
    raw_data = requirement_data.get("raw_data") or {}
    normalized_location = requirement_data.get("normalized_location") or {}
    normalized_size_and_use = requirement_data.get("normalized_size_and_use") or {}

    size_data = normalized_size_and_use.get("size") or {}
    outdoor_space_data = normalized_size_and_use.get("outdoor_space") or {}
    parking_data = normalized_size_and_use.get("parking") or {}
    use_class_data = normalized_size_and_use.get("use_class") or {}

    operator = raw_data.get("operator")
    sector = raw_data.get("sector")
    sub_sector = raw_data.get("sub_sector")

    # Clean basic text fields
    if isinstance(sector, str):
        sector = sector.strip()

    if isinstance(sub_sector, str):
        sub_sector = sub_sector.strip()

    location_raw_text = normalized_location.get("raw_text")

    min_size_sqft = size_data.get("min_sq_ft")
    max_size_sqft = size_data.get("max_sq_ft")
    target_size_sqft = size_data.get("target_sq_ft")

    outdoor_space_required = outdoor_space_data.get("required")
    target_outdoor_space_sqft = outdoor_space_data.get("target_sq_ft")

    parking_required = parking_data.get("required")
    target_parking_spaces = parking_data.get("target_spaces")

    freehold_leasehold = raw_data.get("freehold_leasehold")
    building_type = raw_data.get("building_type")
    servicing = raw_data.get("servicing")

    accepted_use_classes = use_class_data.get("accepted_use_classes") or []
    excluded_use_classes = use_class_data.get("excluded_use_classes") or []

    sql = """
        INSERT INTO requirements (
            normalized,
            operator,
            sector,
            sub_sector,
            location_raw_text,
            min_size_sqft,
            max_size_sqft,
            target_size_sqft,
            outdoor_space_required,
            target_outdoor_space_sqft,
            parking_required,
            target_parking_spaces,
            freehold_leasehold,
            building_type,
            servicing,
            accepted_use_classes,
            excluded_use_classes,
            raw_data,
            normalized_location,
            normalized_size_and_use
        )
        VALUES (
            %(normalized)s,
            %(operator)s,
            %(sector)s,
            %(sub_sector)s,
            %(location_raw_text)s,
            %(min_size_sqft)s,
            %(max_size_sqft)s,
            %(target_size_sqft)s,
            %(outdoor_space_required)s,
            %(target_outdoor_space_sqft)s,
            %(parking_required)s,
            %(target_parking_spaces)s,
            %(freehold_leasehold)s,
            %(building_type)s,
            %(servicing)s,
            %(accepted_use_classes)s,
            %(excluded_use_classes)s,
            %(raw_data)s,
            %(normalized_location)s,
            %(normalized_size_and_use)s
        )
        RETURNING id;
    """

    values = {
        "normalized": normalized,
        "operator": operator,
        "sector": sector,
        "sub_sector": sub_sector,
        "location_raw_text": location_raw_text,
        "min_size_sqft": min_size_sqft,
        "max_size_sqft": max_size_sqft,
        "target_size_sqft": target_size_sqft,
        "outdoor_space_required": outdoor_space_required,
        "target_outdoor_space_sqft": target_outdoor_space_sqft,
        "parking_required": parking_required,
        "target_parking_spaces": target_parking_spaces,
        "freehold_leasehold": freehold_leasehold,
        "building_type": building_type,
        "servicing": servicing,
        "accepted_use_classes": accepted_use_classes,
        "excluded_use_classes": excluded_use_classes,
        "raw_data": Json(raw_data),
        "normalized_location": Json(normalized_location),
        "normalized_size_and_use": Json(normalized_size_and_use),
    }

    try:
        with conn.cursor() as cur:
            cur.execute(sql, values)
            requirement_id = cur.fetchone()[0]
        conn.commit()
        return str(requirement_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_requirement(requirement_id: str, update_data: Dict[str, Any]) -> bool:
    conn = db_connection()

    if not requirement_id:
        raise ValueError("Missing required field: requirement_id")

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT normalized, raw_data, normalized_location, normalized_size_and_use
                FROM requirements
                WHERE id = %s;
                """,
                (requirement_id,),
            )
            existing_row = cur.fetchone()

            if existing_row is None:
                conn.commit()
                return False

            raw_data = existing_row.get("raw_data") or {}

            normalized_location = update_data.get("normalized_location")
            if normalized_location is None:
                normalized_location = existing_row.get("normalized_location") or {}

            normalized_size_and_use = update_data.get("normalized_size_and_use")
            if normalized_size_and_use is None:
                normalized_size_and_use = existing_row.get("normalized_size_and_use") or {}

            if "normalized" in update_data:
                normalized = update_data["normalized"]
            elif normalized_location or normalized_size_and_use:
                normalized = True
            else:
                normalized = existing_row.get("normalized")

            size_data = normalized_size_and_use.get("size") or {}
            outdoor_space_data = normalized_size_and_use.get("outdoor_space") or {}
            parking_data = normalized_size_and_use.get("parking") or {}
            use_class_data = normalized_size_and_use.get("use_class") or {}

            min_size_sqft = size_data.get("min_sq_ft")
            max_size_sqft = size_data.get("max_sq_ft")
            target_size_sqft = size_data.get("target_sq_ft")

            outdoor_space_required = outdoor_space_data.get("required")
            target_outdoor_space_sqft = outdoor_space_data.get("target_sq_ft")

            parking_required = parking_data.get("required")
            target_parking_spaces = parking_data.get("target_spaces")

            freehold_leasehold = raw_data.get("freehold_leasehold")
            building_type = raw_data.get("building_type")
            servicing = raw_data.get("servicing")

            accepted_use_classes = use_class_data.get("accepted_use_classes") or []
            excluded_use_classes = use_class_data.get("excluded_use_classes") or []

            sql = """
                UPDATE requirements
                SET
                    normalized = %(normalized)s,
                    min_size_sqft = %(min_size_sqft)s,
                    max_size_sqft = %(max_size_sqft)s,
                    target_size_sqft = %(target_size_sqft)s,
                    outdoor_space_required = %(outdoor_space_required)s,
                    target_outdoor_space_sqft = %(target_outdoor_space_sqft)s,
                    parking_required = %(parking_required)s,
                    target_parking_spaces = %(target_parking_spaces)s,
                    freehold_leasehold = %(freehold_leasehold)s,
                    building_type = %(building_type)s,
                    servicing = %(servicing)s,
                    accepted_use_classes = %(accepted_use_classes)s,
                    excluded_use_classes = %(excluded_use_classes)s,
                    normalized_location = %(normalized_location)s,
                    normalized_size_and_use = %(normalized_size_and_use)s,
                    updated_at = now()
                WHERE id = %(requirement_id)s
                RETURNING id;
            """

            values = {
                "requirement_id": requirement_id,
                "normalized": normalized,
                "min_size_sqft": min_size_sqft,
                "max_size_sqft": max_size_sqft,
                "target_size_sqft": target_size_sqft,
                "outdoor_space_required": outdoor_space_required,
                "target_outdoor_space_sqft": target_outdoor_space_sqft,
                "parking_required": parking_required,
                "target_parking_spaces": target_parking_spaces,
                "freehold_leasehold": freehold_leasehold,
                "building_type": building_type,
                "servicing": servicing,
                "accepted_use_classes": accepted_use_classes,
                "excluded_use_classes": excluded_use_classes,
                "normalized_location": Json(normalized_location),
                "normalized_size_and_use": Json(normalized_size_and_use),
            }

            cur.execute(sql, values)
            updated = cur.fetchone()

        conn.commit()
        return updated is not None
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass

# =====================================================================
# SECTION 3: MATCHING TASKS & PROGRESS MANAGEMENT
# =====================================================================

def insert_matching_task(task_data: Dict[str, Any]) -> Optional[int]:
    """
    Insert a matching task record.

    Expected input shape:
    {
        "name": "...",  # Optional, DB trigger can auto-generate it
        "requirement_id": "...",
        "property_ids": ["uuid-1", "uuid-2"],
        "weights": {...},
        "status": "pending|running|completed|failed|cancelled",
        "progress_done": 5,
        "progress_total": 500,
        "notes": "...",
        "error": "..."
    }

    Returns:
        Optional[int]: The matching task bigint id.
    """
    conn = db_connection()

    requirement_id = task_data.get("requirement_id")
    property_ids = task_data.get("property_ids") or []
    weights = task_data.get("weights") or {}
    name = task_data.get("name")
    status = task_data.get("status", "pending")
    notes = task_data.get("notes")
    error = task_data.get("error")

    progress_done = task_data.get("progress_done", 0)
    progress_total = task_data.get("progress_total")

    if not requirement_id:
        raise ValueError("Missing required field: requirement_id")

    if progress_total is None:
        progress_total = len(property_ids)

    sql = """
        INSERT INTO matching_tasks (
            name,
            requirement_id,
            property_ids,
            weights,
            status,
            progress_done,
            progress_total,
            notes,
            error
        )
        VALUES (
            %(name)s,
            %(requirement_id)s,
            %(property_ids)s::uuid[],
            %(weights)s,
            %(status)s,
            %(progress_done)s,
            %(progress_total)s,
            %(notes)s,
            %(error)s
        )
        RETURNING id;
    """

    values = {
        "name": name,
        "requirement_id": requirement_id,
        "property_ids": property_ids,
        "weights": Json(weights),
        "status": status,
        "progress_done": progress_done,
        "progress_total": progress_total,
        "notes": notes,
        "error": error,
    }

    try:
        with conn.cursor() as cur:
            cur.execute(sql, values)
            task_id = cur.fetchone()[0]
        conn.commit()
        return int(task_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def create_matching_task(
    requirement_id: str,
    property_ids: list[str],
    name: Optional[str] = None,
    status: Optional[str] = "pending"
) -> Optional[int]:
    """
    Create a matching task with the minimum required inputs.

    Args:
        requirement_id: Requirement UUID.
        property_ids: List of property UUIDs.
        name: Optional task name. If omitted, the DB trigger generates it.
        status: Optional task status. Defaults to "pending".

    Returns:
        Optional[int]: The matching task bigint id.
    """
    conn = db_connection()

    if not requirement_id:
        raise ValueError("Missing required field: requirement_id")

    if property_ids is None:
        raise ValueError("Missing required field: property_ids")

    sql = """
        INSERT INTO matching_tasks (
            name,
            requirement_id,
            property_ids,
            status,
            progress_done,
            progress_total
        )
        VALUES (
            %(name)s,
            %(requirement_id)s,
            %(property_ids)s::uuid[],
            %(status)s,
            0,
            %(progress_total)s
        )
        RETURNING id;
    """

    values = {
        "name": name,
        "requirement_id": requirement_id,
        "property_ids": property_ids,
        "status": status,
        "progress_total": len(property_ids),
    }

    try:
        with conn.cursor() as cur:
            cur.execute(sql, values)
            task_id = cur.fetchone()[0]
        conn.commit()
        return int(task_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_matching_task_status(task_id: int, status: str) -> bool:
    """
    Update the status of a matching task.

    Args:
        task_id: ID of the matching task.
        status: New status for the task.

    Returns:
        bool: True if the update affected any rows, False otherwise.
    """
    conn = db_connection()

    sql = """
        UPDATE matching_tasks
        SET status = %s
        WHERE id = %s
        RETURNING id;
    """

    try:
        with conn.cursor() as cur:
            cur.execute(sql, (status, task_id))
            updated = cur.fetchone()
        conn.commit()
        return updated is not None
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_matching_task_progress_total(task_id: int, progress_total: int) -> bool:
    """
    Update the total-property count of a matching task.

    Args:
        task_id: ID of the matching task.
        progress_total: The total integer value to set.

    Returns:
        bool: True if the update succeeded, False otherwise.
    """
    conn = db_connection()

    sql = """
        UPDATE matching_tasks
        SET progress_total = %s
        WHERE id = %s
        RETURNING id;
    """

    try:
        with conn.cursor() as cur:
            cur.execute(sql, (progress_total, task_id))
            updated = cur.fetchone()
        conn.commit()
        return updated is not None
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_matching_task_progress_done(task_id: int, progress_done: int) -> bool:
    """
    Update the processed-property count of a matching task.

    Args:
        task_id: ID of the matching task.
        progress_done: The progress integer value to set.

    Returns:
        bool: True if the update succeeded, False otherwise.
    """
    conn = db_connection()

    sql = """
        UPDATE matching_tasks
        SET progress_done = %s
        WHERE id = %s
        RETURNING id;
    """

    try:
        with conn.cursor() as cur:
            cur.execute(sql, (progress_done, task_id))
            updated = cur.fetchone()
        conn.commit()
        return updated is not None
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_matching_task_notes(task_id: int, notes: Optional[str]) -> bool:
    """
    Update the notes field of a matching task.

    Args:
        task_id: ID of the matching task.
        notes: Updated notes text or None.

    Returns:
        bool: True if the update succeeded, False otherwise.
    """
    conn = db_connection()

    sql = """
        UPDATE matching_tasks
        SET notes = %s
        WHERE id = %s
        RETURNING id;
    """

    try:
        with conn.cursor() as cur:
            cur.execute(sql, (notes, task_id))
            updated = cur.fetchone()
        conn.commit()
        return updated is not None
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_matching_task_error(task_id: int, error: Optional[str]) -> bool:
    """
    Update the error field of a matching task.

    Args:
        task_id: ID of the matching task.
        error: String containing exception/error description, or None.

    Returns:
        bool: True if the update succeeded, False otherwise.
    """
    conn = db_connection()

    sql = """
        UPDATE matching_tasks
        SET error = %s
        WHERE id = %s
        RETURNING id;
    """

    try:
        with conn.cursor() as cur:
            cur.execute(sql, (error, task_id))
            updated = cur.fetchone()
        conn.commit()
        return updated is not None
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


# =====================================================================
# SECTION 4: MATCHING SCORES INSERTION & UPDATES
# =====================================================================

def insert_matching_score(score_data: Dict[str, Any], conn: Optional[Any] = None) -> Optional[int]:
    """
    Insert or update a matching score row for a single task/property pair.

    Expected input shape:
    {
        "task_id": 1,
        "property_id": "uuid",  # or "prop_id"
        "requirement_id": "uuid",
        "listing_id": "...",
        "full_address": "...",
        "website_url": "...",
        "success": True,
        "hard_gate_passed": True,
        "hard_gate_rejected_by": ["size", "location"],  # or "size, location"
        "hard_gates": [...],
        "score": 0,
        "locality_fit_score": 0,
        ...
        "detailed_scores": {...}
    }

    Returns:
        Optional[int]: The matching_scores bigint id.
    """
    if conn is None:
        conn = db_connection()

    task_id = score_data.get("task_id")
    property_id = score_data.get("property_id") or score_data.get("prop_id")
    requirement_id = score_data.get("requirement_id")

    if not task_id:
        raise ValueError("Missing required field: task_id")

    if not property_id:
        raise ValueError("Missing required field: property_id")

    if not requirement_id:
        raise ValueError("Missing required field: requirement_id")

    hard_gate_rejected_by = score_data.get("hard_gate_rejected_by") or []
    if isinstance(hard_gate_rejected_by, str):
        hard_gate_rejected_by = [
            item.strip()
            for item in hard_gate_rejected_by.split(",")
            if item.strip()
        ]

    hard_gates = score_data.get("hard_gates") or []
    detailed_scores = score_data.get("detailed_scores") or {}

    sql = """
        INSERT INTO matching_scores (
            task_id,
            property_id,
            requirement_id,
            listing_id,
            full_address,
            website_url,
            success,
            hard_gate_passed,
            hard_gate_rejected_by,
            hard_gates,
            score,
            locality_fit_score,
            locality_fit_score_confidence,
            micro_location_fit_score,
            micro_location_fit_score_confidence,
            transport_proximity_fit_score,
            transport_proximity_fit_score_confidence,
            demand_signal_fit_score,
            demand_signal_fit_score_confidence,
            property_size_fit_score,
            property_size_fit_score_confidence,
            outside_space_fit_score,
            outside_space_fit_score_confidence,
            site_footprint_fit_score,
            site_footprint_fit_score_confidence,
            parking_space_fit_score,
            parking_space_fit_score_confidence,
            building_type_fit_score,
            building_type_fit_score_confidence,
            use_class_fit_score,
            use_class_fit_score_confidence,
            planning_restriction_fit_score,
            planning_restriction_fit_score_confidence,
            current_use_fit_score,
            current_use_fit_score_confidence,
            occupational_status_fit_score,
            occupational_status_fit_score_confidence,
            conversion_complexity_fit_score,
            conversion_complexity_fit_score_confidence,
            detailed_scores
        )
        VALUES (
            %(task_id)s,
            %(property_id)s,
            %(requirement_id)s,
            %(listing_id)s,
            %(full_address)s,
            %(website_url)s,
            %(success)s,
            %(hard_gate_passed)s,
            %(hard_gate_rejected_by)s,
            %(hard_gates)s,
            %(score)s,
            %(locality_fit_score)s,
            %(locality_fit_score_confidence)s,
            %(micro_location_fit_score)s,
            %(micro_location_fit_score_confidence)s,
            %(transport_proximity_fit_score)s,
            %(transport_proximity_fit_score_confidence)s,
            %(demand_signal_fit_score)s,
            %(demand_signal_fit_score_confidence)s,
            %(property_size_fit_score)s,
            %(property_size_fit_score_confidence)s,
            %(outside_space_fit_score)s,
            %(outside_space_fit_score_confidence)s,
            %(site_footprint_fit_score)s,
            %(site_footprint_fit_score_confidence)s,
            %(parking_space_fit_score)s,
            %(parking_space_fit_score_confidence)s,
            %(building_type_fit_score)s,
            %(building_type_fit_score_confidence)s,
            %(use_class_fit_score)s,
            %(use_class_fit_score_confidence)s,
            %(planning_restriction_fit_score)s,
            %(planning_restriction_fit_score_confidence)s,
            %(current_use_fit_score)s,
            %(current_use_fit_score_confidence)s,
            %(occupational_status_fit_score)s,
            %(occupational_status_fit_score_confidence)s,
            %(conversion_complexity_fit_score)s,
            %(conversion_complexity_fit_score_confidence)s,
            %(detailed_scores)s
        )
        ON CONFLICT (task_id, property_id)
        DO UPDATE SET
            requirement_id = EXCLUDED.requirement_id,
            listing_id = EXCLUDED.listing_id,
            full_address = EXCLUDED.full_address,
            website_url = EXCLUDED.website_url,
            success = EXCLUDED.success,
            hard_gate_passed = EXCLUDED.hard_gate_passed,
            hard_gate_rejected_by = EXCLUDED.hard_gate_rejected_by,
            hard_gates = EXCLUDED.hard_gates,
            score = EXCLUDED.score,
            locality_fit_score = EXCLUDED.locality_fit_score,
            locality_fit_score_confidence = EXCLUDED.locality_fit_score_confidence,
            micro_location_fit_score = EXCLUDED.micro_location_fit_score,
            micro_location_fit_score_confidence = EXCLUDED.micro_location_fit_score_confidence,
            transport_proximity_fit_score = EXCLUDED.transport_proximity_fit_score,
            transport_proximity_fit_score_confidence = EXCLUDED.transport_proximity_fit_score_confidence,
            demand_signal_fit_score = EXCLUDED.demand_signal_fit_score,
            demand_signal_fit_score_confidence = EXCLUDED.demand_signal_fit_score_confidence,
            property_size_fit_score = EXCLUDED.property_size_fit_score,
            property_size_fit_score_confidence = EXCLUDED.property_size_fit_score_confidence,
            outside_space_fit_score = EXCLUDED.outside_space_fit_score,
            outside_space_fit_score_confidence = EXCLUDED.outside_space_fit_score_confidence,
            site_footprint_fit_score = EXCLUDED.site_footprint_fit_score,
            site_footprint_fit_score_confidence = EXCLUDED.site_footprint_fit_score_confidence,
            parking_space_fit_score = EXCLUDED.parking_space_fit_score,
            parking_space_fit_score_confidence = EXCLUDED.parking_space_fit_score_confidence,
            building_type_fit_score = EXCLUDED.building_type_fit_score,
            building_type_fit_score_confidence = EXCLUDED.building_type_fit_score_confidence,
            use_class_fit_score = EXCLUDED.use_class_fit_score,
            use_class_fit_score_confidence = EXCLUDED.use_class_fit_score_confidence,
            planning_restriction_fit_score = EXCLUDED.planning_restriction_fit_score,
            planning_restriction_fit_score_confidence = EXCLUDED.planning_restriction_fit_score_confidence,
            current_use_fit_score = EXCLUDED.current_use_fit_score,
            current_use_fit_score_confidence = EXCLUDED.current_use_fit_score_confidence,
            occupational_status_fit_score = EXCLUDED.occupational_status_fit_score,
            occupational_status_fit_score_confidence = EXCLUDED.occupational_status_fit_score_confidence,
            conversion_complexity_fit_score = EXCLUDED.conversion_complexity_fit_score,
            conversion_complexity_fit_score_confidence = EXCLUDED.conversion_complexity_fit_score_confidence,
            detailed_scores = EXCLUDED.detailed_scores,
            updated_at = now()
        RETURNING id;
    """

    values = {
        "task_id": task_id,
        "property_id": property_id,
        "requirement_id": requirement_id,
        "listing_id": score_data.get("listing_id"),
        "full_address": score_data.get("full_address"),
        "website_url": score_data.get("website_url"),
        "success": score_data.get("success", False),
        "hard_gate_passed": score_data.get("hard_gate_passed", False),
        "hard_gate_rejected_by": hard_gate_rejected_by,
        "hard_gates": Json(hard_gates),
        "score": score_data.get("score", 0),
        "locality_fit_score": score_data.get("locality_fit_score", 0),
        "locality_fit_score_confidence": score_data.get("locality_fit_score_confidence", 0),
        "micro_location_fit_score": score_data.get("micro_location_fit_score", 0),
        "micro_location_fit_score_confidence": score_data.get("micro_location_fit_score_confidence", 0),
        "transport_proximity_fit_score": score_data.get("transport_proximity_fit_score", 0),
        "transport_proximity_fit_score_confidence": score_data.get("transport_proximity_fit_score_confidence", 0),
        "demand_signal_fit_score": score_data.get("demand_signal_fit_score", 0),
        "demand_signal_fit_score_confidence": score_data.get("demand_signal_fit_score_confidence", 0),
        "property_size_fit_score": score_data.get("property_size_fit_score", 0),
        "property_size_fit_score_confidence": score_data.get("property_size_fit_score_confidence", 0),
        "outside_space_fit_score": score_data.get("outside_space_fit_score", 0),
        "outside_space_fit_score_confidence": score_data.get("outside_space_fit_score_confidence", 0),
        "site_footprint_fit_score": score_data.get("site_footprint_fit_score", 0),
        "site_footprint_fit_score_confidence": score_data.get("site_footprint_fit_score_confidence", 0),
        "parking_space_fit_score": score_data.get("parking_space_fit_score", 0),
        "parking_space_fit_score_confidence": score_data.get("parking_space_fit_score_confidence", 0),
        "building_type_fit_score": score_data.get("building_type_fit_score", 0),
        "building_type_fit_score_confidence": score_data.get("building_type_fit_score_confidence", 0),
        "use_class_fit_score": score_data.get("use_class_fit_score", 0),
        "use_class_fit_score_confidence": score_data.get("use_class_fit_score_confidence", 0),
        "planning_restriction_fit_score": score_data.get("planning_restriction_fit_score", 0),
        "planning_restriction_fit_score_confidence": score_data.get("planning_restriction_fit_score_confidence", 0),
        "current_use_fit_score": score_data.get("current_use_fit_score", 0),
        "current_use_fit_score_confidence": score_data.get("current_use_fit_score_confidence", 0),
        "occupational_status_fit_score": score_data.get("occupational_status_fit_score", 0),
        "occupational_status_fit_score_confidence": score_data.get("occupational_status_fit_score_confidence", 0),
        "conversion_complexity_fit_score": score_data.get("conversion_complexity_fit_score", 0),
        "conversion_complexity_fit_score_confidence": score_data.get("conversion_complexity_fit_score_confidence", 0),
        "detailed_scores": Json(detailed_scores),
    }

    try:
        with conn.cursor() as cur:
            cur.execute(sql, values)
            score_id = cur.fetchone()[0]
        conn.commit()
        return int(score_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass

def update_final_score(score_id: int, final_score: float) -> bool:
    """
    Update the final score of a matching_scores record after all processing is complete.

    Args:
        score_id: ID of the matching score record.
        final_score: Numeric score value to store.

    Returns:
        bool: True if the update succeeded, False otherwise.
    """
    conn = db_connection()

    sql = """
        UPDATE matching_scores
        SET score = %s
        WHERE id = %s
        RETURNING id;
    """

    try:
        with conn.cursor() as cur:
            cur.execute(sql, (final_score, score_id))
            updated = cur.fetchone()
        conn.commit()
        return updated is not None
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass

# =====================================================================
# SECTION 4.1: BULK WEIGHTED SCORES UPDATES
# =====================================================================

def insert_weight_adjusted_score_rows(rows, conn=None):
    owns_connection = conn is None
    if conn is None:
        conn = db_connection()

    if not rows:
        return 0

    columns = list(rows[0].keys())
    json_columns = {"hard_gates", "detailed_scores"}

    values = [
        tuple(
            Json(row[column]) if column in json_columns and row[column] is not None else row[column]
            for column in columns
        )
        for row in rows
    ]

    query = f"""
        INSERT INTO matching_scores ({", ".join(columns)})
        VALUES %s
    """

    try:
        with conn.cursor() as cursor:
            execute_values(cursor, query, values)
        conn.commit()
        return len(rows)
    except Exception:
        conn.rollback()
        raise
    finally:
        if owns_connection:
            try:
                conn.close()
            except Exception:
                pass

# =====================================================================
# SECTION 5: DATABASE UTILITIES & METADATA
# =====================================================================

def clear_table(conn, table_name: str, restart_identity: bool = True) -> None:
    """
    Delete all records from a given table.

    Allowed tables:
        - properties
        - requirements

    Args:
        conn: Active psycopg2 connection.
        table_name: Table to clear.
        restart_identity: Resets auto-increment/identity counters if True.

    Returns:
        None
    """
    allowed_tables = {"properties", "requirements"}

    if table_name not in allowed_tables:
        raise ValueError(
            f"Invalid table name: {table_name}. "
            f"Allowed tables: {', '.join(allowed_tables)}"
        )

    if restart_identity:
        sql = f"TRUNCATE TABLE {table_name} RESTART IDENTITY;"
    else:
        sql = f"TRUNCATE TABLE {table_name};"

    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def get_table_schema(table_names: list[str]):
    """
    Fetch structural descriptions for the given database tables.

    Args:
        table_names: List of table name strings.

    Returns:
        dict: Schema mapping with detailed column attributes.
    """
    conn = db_connection()
    cursor = conn.cursor()

    placeholders = ', '.join(['%s'] * len(table_names))

    cursor.execute(f"""
        SELECT
            table_name,
            column_name,
            data_type,
            is_nullable,
            column_default
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name IN ({placeholders})
        ORDER BY table_name, ordinal_position;
    """, table_names)

    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    # Group columns by table
    schemas = {}
    for table_name, column_name, data_type, is_nullable, column_default in rows:
        if table_name not in schemas:
            schemas[table_name] = []
        schemas[table_name].append({
            "column"  : column_name,
            "type"    : data_type,
            "nullable": is_nullable,
            "default" : column_default
        })

    return schemas


def save_sample_data(table_names: list[str], sample_size: int = 10, output_dir: str = "sample_data"):
    """
    Fetch a sample of rows from given tables and save them as individual JSON files.

    Args:
        table_names: List of tables to query.
        sample_size: Maximum number of rows to save per table.
        output_dir: Path to directory where the outputs should be written.
    """
    conn = db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)  # Each row comes back as a dict

    for table in table_names:
        cursor.execute(f"SELECT * FROM {table} LIMIT %s;", (sample_size,))
        rows = cursor.fetchall()

        # Create a folder per table e.g. sample_data/properties/
        table_dir = os.path.join(output_dir, table)
        os.makedirs(table_dir, exist_ok=True)

        for i, row in enumerate(rows):
            file_path = os.path.join(table_dir, f"row_{i+1}.json")
            with open(file_path, "w") as f:
                json.dump(dict(row), f, indent=2, default=str)  # default=str handles dates/decimals

        print(f"[{table}] Saved {len(rows)} rows to '{table_dir}/'")

    cursor.close()
    conn.close()


# =====================================================================
# SECTION 6: QUERY & RETRIEVAL FUNCTIONS
# =====================================================================

def get_all_requirements():
    """
    Fetch all requirement records from the database.

    Returns:
        List[dict]: All requirements as RealDictCursor dictionary records.
    """
    conn = db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM requirements")
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def get_all_properties(batch_id: int = 1):
    """
    Fetch all property records filtered by batch_id.

    Args:
        batch_id: The batch ID to query. Defaults to 1.

    Returns:
        List[dict]: Properties list as RealDictCursor dictionary records.
    """
    conn = db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM properties WHERE batch_id = %s", (batch_id,))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def get_requirements_for_normalization():
    """
    Fetch requirements that are marked as not normalized, for use in the normalization process.

    Returns:
        List[dict]: List of unnormalized requirement records.
    """
    conn = db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM requirements WHERE normalized = false")
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def get_properties_for_normalization():
    """
    Fetch properties that are marked as not normalized, for use in the normalization process.

    Returns:
        List[dict]: List of unnormalized property records.
    """
    conn = db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM properties WHERE normalized = false")
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def get_matching_tasks_by_status(status: str, task_type: Optional[str] = "normal"):
    """
    Fetch matching tasks filtered by their status.

    Args:
        status: Status string to filter by (e.g. "pending", "running", "completed").
        task_type: Optional string to filter by task type (e.g. "normal", "weights_adjusted"). Defaults to "normal".

    Returns:
        List[dict]: List of matching task records with the given status.
    """
    conn = db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM matching_tasks WHERE status = %s AND task_type = %s", (status, task_type))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def get_property_ids_by_batch_id(batch_id: int):
    """
    Fetch all property IDs (UUIDs) for properties in a specific batch.

    Args:
        batch_id: Batch identifier.

    Returns:
        List[str]: List of property UUID strings.
    """
    conn = db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT id FROM properties WHERE batch_id = %s", (batch_id,))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    
    ids = []
    for row in rows:
        ids.append(row['id'])
    return ids


def get_requirement_by_id(req_id: str):
    """
    Fetch a single requirement by its UUID.

    Args:
        req_id: Requirement UUID string.

    Returns:
        Optional[dict]: The matching requirement record, or None if not found.
    """
    conn = db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM requirements WHERE id = %s", (req_id,))
    row = cursor.fetchone()
    cursor.close()
    conn.close()
    return row


def get_property_by_id(prop_id: str):
    """
    Fetch a single property by its UUID.

    Args:
        prop_id: Property UUID string.

    Returns:
        Optional[dict]: The matching property record, or None if not found.
    """
    conn = db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM properties WHERE id = %s", (prop_id,))
    row = cursor.fetchone()
    cursor.close()
    conn.close()
    return row


def get_properties_by_ids(property_ids: list[str]):
    """
    Fetch properties that match a list of UUIDs.

    Args:
        property_ids: List of property UUID strings.

    Returns:
        List[dict]: Matching property records.
    """
    conn = db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    placeholders = ', '.join(['%s'] * len(property_ids))
    cursor.execute(f"SELECT * FROM properties WHERE id IN ({placeholders})", property_ids)
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def get_matching_scores_by_task_id(task_id: int):
    """
    Fetch all matching score records generated for a specific matching task.

    Args:
        task_id: ID of the matching task.

    Returns:
        List[dict]: List of matching scores.
    """
    conn = db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM matching_scores WHERE task_id = %s", (task_id,))
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


# =====================================================================
# SECTION 7: ENTRY POINT / TEST SCRIPT
# =====================================================================

if __name__ == "__main__":
    # conn = db_connection()
    # clear_table(conn, "requirements")
    # conn.close()

    # save_sample_data(["properties", "requirements"], sample_size=13)

    properties = get_all_properties()
    print(f"Properties found: {len(properties)}")
    
    requirements = get_all_requirements()
    print(f"Requirements found: {len(requirements)}")
