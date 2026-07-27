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

async def process_a_property(raw_data: dict) -> dict:
    quality_flags = []

    # Step 1: Format Trans Type
    transaction_type, tenure, flags = normalize_property_trans_type(raw_data["trans_type"])
    quality_flags.extend(flags)

    # Step 2: Normalize Address
    full_address, address_fields, flags = normalize_property_address(raw_data["address_1"], raw_data["address_2"], raw_data["address_3"], raw_data["postcode"])
    quality_flags.extend(flags)

    # Step 3: Normalize Sector and  Subsector
    sector = raw_data["sector"].lower().strip().replace(" ", "_")
    sub_sector = raw_data["subsector"].lower().strip().replace(" ", "_")

    # Step 4: Normalize Price and Size
    price = raw_data["listing_price"]
    property_size_sqft = raw_data["property_size_sqft"]

    # Step 5: Normalize Source and URL
    source, url, listing_id = normalize_property_source_and_url(raw_data.get("source", None), raw_data["website_url"])

    # Step 6: Normalize Parking Spaces
    parking = raw_data["parking"]

    # Step 7: Description Quality Check
    if raw_data["description"] is None or raw_data["description"] == "":
        quality_flags.append("missing_description")

    # Step 8: Geocode the address to get lat/lng
    coordinates, coord_source, address_component, flags = property_geocoding(full_address, raw_data["coord_source"], raw_data["latitude"], raw_data["longitude"])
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
        "postal_code": raw_data["postcode"],
        "sector": sector,
        "sub_sector": sub_sector,
        "price": price,
        "property_size_sqft": property_size_sqft,
        "parking": parking,
        "latitude": lat,
        "longitude": lng,
        "status": raw_data["status"],
        "website_url": url,
        "normalized_data": {
            "transaction_type": transaction_type,
            "tenure": tenure,
            "address_fields": address_fields,
            "full_address": full_address,
            "postal_code": raw_data["postcode"],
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
    repeat_errors = 0
    while len(properties) > 0 and repeat_errors < MAX_REPEAT_ERRORS:
        raw_data = properties[0]["raw_data"]
        try:
            # Run the normalization process for a single property
            normalized_data = await process_a_property(raw_data)
            
            # Update the property in the database with the normalized data
            print(f"Updating property ID {properties[0]['id']}")
            update_property(properties[0]["id"], update_data=normalized_data)
            properties.pop(0)
            normalized_count += 1
        except Exception as e:
            print(f"Error normalizing property: {e}")
            repeat_errors += 1

    print(f"Succefully normalized {normalized_count} properties with {repeat_errors} errors.")


if __name__ == "__main__":
    asyncio.run(normalize_properties())
