from __future__ import annotations

import asyncio

from agents import configure_observability, create_normalization_agent
from pydantic_ai import Agent
from normalization.matching_configuration_agent import (
    create_matching_configuration_agent,
    generate_matching_configuration,
)
from normalization.normalization_schema import (
    LocationExtractionSchema,
    SizeAndUseExtractionSchema,
)
from normalization.normalization_tools import LOCATION_TOOLS
from utils.db import (
    get_properties_for_normalization,
    get_requirements_for_normalization,
    update_property,
    update_requirement,
)
from utils.utils import (
    format_raw_fields,
    normalize_property_address,
    normalize_property_source_and_url,
    normalize_property_trans_type,
    property_geocoding,
)
import utils.prompts

MAX_REPEAT_ERRORS = 3


# ==============================================================================
# REQUIREMENT NORMALIZATION
# ==============================================================================

async def process_a_requirement(
    raw_data: dict,
    location_agent: Agent,
    size_and_use_agent: Agent,
    configuration_agent: Agent,
) -> dict:
    """Build one complete normalized requirement without writing to the database."""

    location_user_prompt = format_raw_fields(
        raw_data,
        fields=["location"],
        formatting_method=1,
    )
    size_and_use_user_prompt = format_raw_fields(
        raw_data,
        fields=[
            "size",
            "outdoor_space",
            "parking_spaces",
            "use_class",
            "planning_restriction_minimum_requirement",
        ],
        formatting_method=1,
    )

    location = await location_agent.run(location_user_prompt)
    size_and_use = await size_and_use_agent.run(size_and_use_user_prompt)
    configuration = await generate_matching_configuration(
        raw_data,
        configuration_agent,
    )

    return {
        "normalized": True,
        "raw_data": raw_data,
        "normalized_location": location.output.model_dump() if location else None,
        "normalized_size_and_use": (
            size_and_use.output.model_dump() if size_and_use else None
        ),
        "suggested_matching_configuration": configuration.model_dump(mode="json"),
    }


async def normalize_requirements() -> dict:

    # Step 1: Get not normalized requirements from DB
    requirements = get_requirements_for_normalization()
    if not requirements:
        print("No requirements found for normalization.")
        return
    
    print(f"Found {len(requirements)} requirements for normalization.")
    
    # Step 1.1: [OPTIONAL] Configure observability for agents
    # configure_observability()

    # Step 2: Create normalization agents
    location_agent = create_normalization_agent(
        name="LocationNormalizationAgent",
        instructions=utils.prompts.LOCATION_REQUIREMENT_NORMALIZATION_PROMPT,
        output_type=LocationExtractionSchema,
        tools=LOCATION_TOOLS
    )

    size_and_use_agent = create_normalization_agent(
        name="SizeAndUseNormalizationAgent",
        instructions=utils.prompts.SIZE_AND_USE_NORMALIZATION_PROMPT,
        output_type=SizeAndUseExtractionSchema
    )
    configuration_agent = create_matching_configuration_agent()
    print("Normalization agents created successfully.")

    # Step 3: Process each requirement
    normalized_count = 0
    repeat_errors = 0
    while len(requirements) > 0 and repeat_errors < MAX_REPEAT_ERRORS:
        raw_data = requirements[0]["raw_data"]
        print(raw_data)
        try:
            normalized_data = await process_a_requirement(
                raw_data,
                location_agent,
                size_and_use_agent,
                configuration_agent,
            )
            
            # update database
            print(
                f"Updating requirement ID {requirements[0]['id']} "
                f"with operator: {requirements[0]['operator']}"
            )
            updated = update_requirement(
                requirement_id=requirements[0]["id"],
                update_data=normalized_data,
            )
            if not updated:
                raise RuntimeError(
                    f"Requirement {requirements[0]['id']} was not updated"
                )
            requirements.pop(0)
            normalized_count += 1
        except Exception as e:
            print(f"Error normalizing requirement: {e}")
            repeat_errors += 1

    print(f"Normalization completed. Total normalized: {normalized_count}, Total errors: {repeat_errors}")


# ==============================================================================
# PROPERTIES NORMALIZATION
# ==============================================================================

def optional_text(value: object) -> str | None:
    """Return cleaned text, or None when a raw value has no usable text."""

    if not isinstance(value, str):
        return None

    cleaned_value = value.strip()
    if not cleaned_value:
        return None

    return cleaned_value


def is_canonical_property(raw_data: dict) -> bool:
    """Identify a validated canonical observation staged by the ingestion API."""

    return "source_listing_id" in raw_data


def property_transaction_and_tenure(raw_data: dict) -> tuple[str, str, list[str]]:
    """Read canonical transaction facts or normalize their legacy equivalent."""

    if is_canonical_property(raw_data):
        transaction_type = optional_text(raw_data.get("transaction_type")) or "unknown"
        tenure = optional_text(raw_data.get("tenure")) or "unknown"
        flags = ["unknown_tenure"] if tenure == "unknown" else []
        return transaction_type, tenure, flags

    transaction_value = optional_text(raw_data.get("trans_type"))
    return normalize_property_trans_type(transaction_value)


def property_address(raw_data: dict) -> tuple[str | None, list[str], list[str]]:
    """Read one canonical address or normalize legacy spreadsheet address lines."""

    if is_canonical_property(raw_data):
        address = optional_text(raw_data.get("address"))
        postcode = optional_text(raw_data.get("postcode"))
        flags = []

        if postcode is None:
            flags.append("missing_postal_code")
        if address is None:
            flags.append("missing_address")

        return address, [address] if address else [], flags

    return normalize_property_address(
        raw_data.get("address_1"),
        raw_data.get("address_2"),
        raw_data.get("address_3"),
        raw_data.get("postcode"),
    )


def property_classification(raw_data: dict) -> tuple[str | None, str | None]:
    """Read and normalize the optional sector and sub-sector tokens."""

    sector = optional_text(raw_data.get("sector"))
    sub_sector_key = "sub_sector" if is_canonical_property(raw_data) else "subsector"
    sub_sector = optional_text(raw_data.get(sub_sector_key))

    if sector is not None:
        sector = sector.lower().replace(" ", "_")

    if sub_sector is not None:
        sub_sector = sub_sector.lower().replace(" ", "_")

    return sector, sub_sector


def canonical_missing_fact_flags(
    raw_data: dict,
    sector: str | None,
    sub_sector: str | None,
    property_size_sqft: object,
) -> list[str]:
    """Describe material canonical gaps without inventing fallback values."""

    if not is_canonical_property(raw_data):
        return []

    flags = []
    if sector is None:
        flags.append("missing_sector")
    if sub_sector is None:
        flags.append("missing_sub_sector")
    if property_size_sqft is None:
        flags.append("missing_property_size")

    return flags


def property_identity(raw_data: dict) -> tuple[str, str | None, str | None]:
    """Use canonical identity directly or derive legacy identity from its URL."""

    if is_canonical_property(raw_data):
        source = optional_text(raw_data.get("source")) or "unknown"
        listing_url = optional_text(raw_data.get("listing_url"))
        source_listing_id = raw_data.get("source_listing_id")
        listing_id = (
            source_listing_id if isinstance(source_listing_id, str) else None
        )
        return source, listing_url, listing_id

    return normalize_property_source_and_url(
        raw_data.get("source"),
        raw_data.get("website_url"),
    )


def property_parking(raw_data: dict) -> str | None:
    """Summarize canonical parking evidence or preserve the legacy value."""

    if is_canonical_property(raw_data):
        parking_spaces = raw_data.get("parking_spaces")
        description = optional_text(raw_data.get("parking_description"))

        if isinstance(parking_spaces, int):
            count_summary = (
                "1 space" if parking_spaces == 1 else f"{parking_spaces} spaces"
            )
            return (
                f"{count_summary} — {description}"
                if description
                else count_summary
            )

        return description

    return raw_data.get("parking")


def property_coordinates(
    raw_data: dict,
    full_address: str | None,
) -> tuple[
    tuple[float | None, float | None] | None,
    str | None,
    str | None,
    list[str],
]:
    """Reuse canonical coordinates or resolve an address through geocoding."""

    if is_canonical_property(raw_data):
        latitude = raw_data.get("latitude")
        longitude = raw_data.get("longitude")

        if latitude is not None and longitude is not None:
            return (latitude, longitude), "listing_page", None, []

        if not full_address:
            return None, None, None, ["missing_coordinates"]

        return property_geocoding(full_address, None, None, None)

    return property_geocoding(
        full_address or "",
        raw_data.get("coord_source"),
        raw_data.get("latitude"),
        raw_data.get("longitude"),
    )


async def process_a_property(raw_data: dict) -> dict:
    quality_flags = []

    # Step 1: Format Trans Type
    transaction_type, tenure, flags = property_transaction_and_tenure(raw_data)
    quality_flags.extend(flags)

    # Step 2: Normalize Address
    full_address, address_fields, flags = property_address(raw_data)
    quality_flags.extend(flags)

    # Step 3: Normalize Sector and  Subsector
    sector, sub_sector = property_classification(raw_data)

    # Step 4: Normalize Price and Size
    price_key = "price" if is_canonical_property(raw_data) else "listing_price"
    price = raw_data.get(price_key)
    property_size_sqft = raw_data.get("property_size_sqft")
    quality_flags.extend(
        canonical_missing_fact_flags(
            raw_data,
            sector,
            sub_sector,
            property_size_sqft,
        )
    )

    # Step 5: Normalize Source and URL
    source, url, listing_id = property_identity(raw_data)

    # Step 6: Normalize Parking Spaces
    parking = property_parking(raw_data)

    # Step 7: Description Quality Check
    description = raw_data.get("description")
    if description is None or description == "":
        quality_flags.append("missing_description")

    # Step 8: Geocode the address to get lat/lng
    coordinates, coord_source, address_component, flags = property_coordinates(
        raw_data,
        full_address,
    )
    if coordinates:
        lat, lng = coordinates
    else:
        lat, lng = None, None 
    quality_flags.extend(flags)

    # Step 9: Compile normalized data
    data = {
        "normalized": True,
        "source": source,
        "listing_id": listing_id,
        "transaction_type": transaction_type,
        "tenure": tenure,
        "full_address": full_address,
        "postal_code": raw_data.get("postcode"),
        "sector": sector,
        "sub_sector": sub_sector,
        "price": price,
        "property_size_sqft": property_size_sqft,
        "parking": parking,
        "latitude": lat,
        "longitude": lng,
        "status": raw_data.get("status"),
        "website_url": url,
        "normalized_data": {
            "transaction_type": transaction_type,
            "tenure": tenure,
            "address_fields": address_fields,
            "full_address": full_address,
            "postal_code": raw_data.get("postcode"),
            "sector": sector,
            "sub_sector": sub_sector,
            "price": price,
            "property_size_sqft": property_size_sqft,
            "parking": parking,
            "website_url": url,
            "coord_source": coord_source,
            "coordinates": coordinates,
            "address_component": address_component,
        },
        "quality_flags": quality_flags
    }

    return data


async def normalize_properties():
    # Step 1: Fetch properties from DB that need normalization
    properties = get_properties_for_normalization()
    if not properties:
        print("No properties found for normalization.")
        return
    
    print(f"Found {len(properties)} properties for normalization.")

    # Step 2: Process each property
    normalized_count = 0
    error_count = 0
    while properties:
        property_row = properties.pop(0)
        property_id = property_row["id"]
        try:
            # Run the normalization process for a single property
            normalized_data = await process_a_property(property_row["raw_data"])
            
            # Update the property in the database with the normalized data
            print(f"Updating property ID {property_id}")
            update_property(property_id, update_data=normalized_data)
            normalized_count += 1
        except Exception:
            print(
                f"Error normalizing property ID {property_id}; "
                "leaving it pending for the next cycle."
            )
            error_count += 1

    print(
        f"Successfully normalized {normalized_count} properties "
        f"with {error_count} errors."
    )


if __name__ == "__main__":
    asyncio.run(normalize_properties())
