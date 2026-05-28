import json
from typing import Any

import numpy as np
import pandas as pd
from utils.gmap import extract_location
from utils.db import get_matching_scores_by_task_id, update_final_score

# ==============================================================================
# FILE PARSING FUNCTIONS
# ==============================================================================

def parse_datasheet(file_path: str, sheet_name: int = 0) -> list[dict]:
    """
    Parses an Excel datasheet into a list of dictionaries (records).

    Cleans the column names by converting them to lowercase, stripping leading/trailing
    whitespace, and replacing spaces, hyphens, and slashes with underscores.
    Also replaces all NaN values with None to ensure compatibility with downstream JSON/DB operations.

    Args:
        file_path (str): The absolute or relative path to the Excel file.
        sheet_name (int): The index or name of the sheet to parse. Defaults to 0.

    Returns:
        list[dict]: A list of dictionaries, where each dictionary represents a row in the sheet.
    """
    df = pd.read_excel(file_path, sheet_name=sheet_name)

    # Clean column names
    df.columns = [
        str(col).strip().lower().replace(" ", "_").replace("-", "_").replace("/", "_")
        for col in df.columns
    ]

    # Replace all NaN values with None
    df = df.replace({np.nan: None})

    return df.to_dict(orient="records")


# ==============================================================================
# DATA NORMALIZATION HELPERS
# ==============================================================================

def format_raw_fields(raw_data: dict[str, str], fields: list[str], formatting_method: int = 0) -> str:
    """
    Formats selected fields from a raw data dictionary into a single structured string.

    For each field, the value is cleaned (converted to string, lowercased, and stripped).
    If the value is empty or "-", it is set to "Not specified".
    
    Supported formatting methods:
        - Method 0 (XML-style): Formats as '<field-name>\nvalue\n</field-name>\n\n'
        - Method 1 (Markdown-style): Formats as 'Field Name: `value`\n\n'

    Args:
        raw_data (dict[str, str]): The source data dictionary containing raw field values.
        fields (list[str]): The list of keys to extract and format.
        formatting_method (int): The formatting style to apply (0 for XML tags, 1 for Markdown). Defaults to 0.

    Returns:
        str: The resulting formatted string containing the processed fields.
    """
    formatted_string = ""
    
    for field in fields:
        field_value = str(raw_data[field]).lower().strip()
        if not field_value or field_value == "-" or field_value == "none":
            field_value = "Not specified"
        
        if formatting_method == 0:
            formatted_string += f"<{field.replace('_', '-')}>\n{field_value}\n</{field.replace('_', '-')}>\n\n"
        elif formatting_method == 1:
            formatted_string += f"{field.replace('_', ' ').title()}: `{field_value}`\n\n"
    
    return formatted_string


def normalize_tenure_type(tenure: str) -> list[str]:
    """
    Normalizes a raw tenure string into standard tenure categories (freehold, leasehold, or both).

    Args:
        tenure (str): The raw tenure description string to normalize.

    Returns:
        list[str]: A list containing the normalized tenure terms:
            - ["freehold", "leasehold"] if 'both' is specified.
            - ["freehold"] if 'freehold' is present.
            - ["leasehold"] if 'leasehold' is present.
            - [] if not specified, no preference, N/A, or unrecognized.
    """
    tenure = tenure.lower().strip()
    if not tenure or "not specified" in tenure or "no preference" in tenure or "n/a" in tenure:
        return []
    
    if "both" in tenure:
        return ["freehold", "leasehold"]
    
    elif "freehold" in tenure:
        return ["freehold"]
    
    elif "leasehold" in tenure:
        return ["leasehold"]
    
    return []


def normalize_property_trans_type(raw_trans_type: str):
    """
    Normalizes and formats a raw property transaction type string into a clean, standardized format.
    """

    quality_flags = []
    
    raw_trans_type = raw_trans_type.lower().strip()
    if raw_trans_type == "freehold":
        transaction_type = "buy"
        tenure = "freehold"
    elif raw_trans_type == "leasehold":
        transaction_type = "lease"
        tenure = "leasehold"
    elif raw_trans_type == "buy":
        transaction_type = "buy"
        tenure = "unknown"
    elif raw_trans_type == "share_of_freehold":
        transaction_type = "buy"
        tenure = "share_of_freehold"
    else:
        transaction_type = "unknown"
        tenure = "unknown"

    if tenure == "unknown":
        quality_flags.append("unknown_tenure")
    
    return transaction_type, tenure, quality_flags


def normalize_property_address(address_1: str, address_2: str, address_3: str, postal_code: str):
    """
    Normalizes and formats raw address
    """
    flags = []

    address_fields = [address_1, address_2, address_3]
    non_empty_address_fields = [field for field in address_fields if field]
    if non_empty_address_fields:
        full_address = ", ".join([field for field in non_empty_address_fields])
    else:
        full_address = ""

    if not postal_code or postal_code.strip() == "":
        flags.append("missing_postal_code")

    if len(non_empty_address_fields) < 2:
        flags.append("incomplete_address")

    return full_address, non_empty_address_fields, flags

    
def normalize_property_source_and_url(source: str, url: str):
    """
    Normalizes and formats source and URL fields

    Args:
        source (str): The raw source string to normalize.
        url (str): The raw URL string to normalize.
    """

    if not source or source.strip() == "":
        if "rightmove" in url.lower():
            source = "rightmove"
        else:
            source = "unknown"

    raw_url = url.strip()
    url = raw_url.split("#/?")[0]

    if source == "rightmove":
        listing_id = url.split("/")[-1]
    else:
        listing_id = None

    return source, url, listing_id


def normalize_property_parking(raw_parking: str):
    """
    Normalizes and formats a raw parking data.

    Args:
        parking (str): The raw parking description string to normalize.
    """
    if not raw_parking or raw_parking.strip() == "":
        parking = None
    else:
        if raw_parking == "SG":
            parking = "single_garage"
        elif raw_parking == "OS":
            parking = "off-street_parking"
        elif raw_parking == "NP":
            parking = "no_parking"
        else:
            parking = raw_parking.lower().strip()

    return parking


def property_geocoding(full_address: str, coord_source: str, latitude: float | None, longitude: float | None):
    quality_flags = []

    if not coord_source or coord_source.strip() == "":
        gmap_location = extract_location(full_address)
        if gmap_location:
            coord_source = "gmap"
            coordinates = (gmap_location["latitude"], gmap_location["longitude"])
            address_component = gmap_location["full_text"]
            quality_flags.append("geocode_quality_low")
        else:
            coord_source = None
            coordinates = None
            address_component = None
            quality_flags.append("geocode_not_available")
    else:
        coordinates = (latitude, longitude)
        address_component = None

    return coordinates, coord_source, address_component, quality_flags
    

def build_matching_score_data(
    req_id: str,
    prop: dict[str, Any],
    combined_scores: dict[str, Any] | None = None,
    task_id: int | str | None = None,
    success: bool = False,
) -> dict[str, Any]:
    """
    Builds a database-ready matching score payload from a property and hard-gate evaluation pair.

    Args:
        req_id (str): Requirement UUID.
        prop (dict[str, Any]): Dictionary containing property data and hard-gate evaluation details.
            Expected shape:
            {
                "property": {...},
                "hard_gate_eval": {...}
            }
        combined_scores (dict[str, Any] | None): Flattened score dictionary containing fit scores 
            and confidence values for each category. Defaults to None.
        task_id (int | str | None): Optional matching task identifier. Included in the payload when provided.
        success (bool): Indicates if the overall matching process succeeded. Defaults to False.

    Returns:
        dict[str, Any]: A dictionary containing structured match scores ready for database insertion.
    """
    property_data = prop["property"]
    hard_gate_eval = prop["hard_gate_eval"]

    data = {
        "property_id": property_data["id"],
        "requirement_id": req_id,
        "listing_id": property_data.get("listing_id"),
        "full_address": property_data.get("full_address"),
        "website_url": property_data.get("website_url"),
        "success": success,
        "hard_gate_passed": hard_gate_eval["keep"],
        "hard_gate_rejected_by": hard_gate_eval.get("rejected_by") or [],
        "hard_gates": hard_gate_eval.get("gates") or [],
        "detailed_scores": combined_scores or {},
    }

    if task_id is not None:
        data["task_id"] = task_id

    if combined_scores is None:
        return data

    data.update(
        {
            "locality_fit_score": combined_scores["locality_fit"]["score"],
            "locality_fit_score_confidence": combined_scores["locality_fit"]["confidence"],
            "micro_location_fit_score": combined_scores["micro_location_fit"]["score"],
            "micro_location_fit_score_confidence": combined_scores["micro_location_fit"]["confidence"],
            "transport_proximity_fit_score": combined_scores["transport_proximity_fit"]["score"],
            "transport_proximity_fit_score_confidence": combined_scores["transport_proximity_fit"]["confidence"],
            "demand_signal_fit_score": combined_scores["demand_signal_fit"]["score"],
            "demand_signal_fit_score_confidence": combined_scores["demand_signal_fit"]["confidence"],
            "property_size_fit_score": combined_scores["property_size_fit"]["score"],
            "property_size_fit_score_confidence": combined_scores["property_size_fit"]["confidence"],
            "outside_space_fit_score": combined_scores["outside_space_fit"]["score"],
            "outside_space_fit_score_confidence": combined_scores["outside_space_fit"]["confidence"],
            "site_footprint_fit_score": combined_scores["site_footprint_fit"]["score"],
            "site_footprint_fit_score_confidence": combined_scores["site_footprint_fit"]["confidence"],
            "parking_space_fit_score": combined_scores["parking_space_fit"]["score"],
            "parking_space_fit_score_confidence": combined_scores["parking_space_fit"]["confidence"],
            "building_type_fit_score": combined_scores["building_type_fit"]["score"],
            "building_type_fit_score_confidence": combined_scores["building_type_fit"]["confidence"],
            "use_class_fit_score": combined_scores["use_class_fit"]["score"],
            "use_class_fit_score_confidence": combined_scores["use_class_fit"]["confidence"],
            "planning_restriction_fit_score": combined_scores["planning_restriction_fit"]["score"],
            "planning_restriction_fit_score_confidence": combined_scores["planning_restriction_fit"]["confidence"],
            "current_use_fit_score": combined_scores["current_use_fit"]["score"],
            "current_use_fit_score_confidence": combined_scores["current_use_fit"]["confidence"],
            "occupational_status_fit_score": combined_scores["occupational_status_fit"]["score"],
            "occupational_status_fit_score_confidence": combined_scores["occupational_status_fit"]["confidence"],
            "conversion_complexity_fit_score": combined_scores["conversion_complexity_fit"]["score"],
            "conversion_complexity_fit_score_confidence": combined_scores["conversion_complexity_fit"]["confidence"],
        }
    )

    return data


# ==============================================================================
# PROMPT FORMATTING HELPERS
# ==============================================================================

def format_user_prompt(property_data: dict[str, str], requirement_data: dict[str, str], criteria_group: str) -> str:
    """
    Formats and constructs a prompt string from property and requirement data based on the criteria group.

    Args:
        property_data (dict[str, str]): Dictionary containing the property attributes.
        requirement_data (dict[str, str]): Dictionary containing the operator requirements.
        criteria_group (str): The grouping/category of criteria to format the prompt for.
            Valid values are: 'location', 'building_and_space', 'planning_and_legal', or 'others'.

    Returns:
        str: A formatted prompt string containing the structured Operator Requirements and Property Data.
    """
    # ── REQUIREMENT: basics ───────────────────────────────────────────────────
    req_sector = requirement_data.get("sector", "N/A")
    req_sub_sector = requirement_data.get("sub_sector", "N/A")
    req_operator = requirement_data.get("operator", "N/A")
    req_building_type = requirement_data.get("building_type", "N/A")
    req_freehold_leasehold = requirement_data.get("freehold_leasehold", "N/A")
    req_servicing = requirement_data.get("servicing", "N/A")

    # ── REQUIREMENT: size ─────────────────────────────────────────────────────
    req_size_raw_text = requirement_data.get("normalized_size_and_use", {}).get("size", {}).get("raw_text", "N/A")
    req_size_required = requirement_data.get("normalized_size_and_use", {}).get("size", {}).get("required", False)
    req_target_size_sqft = requirement_data.get("normalized_size_and_use", {}).get("size", {}).get("target_sq_ft", "N/A")
    req_min_size_sqft = requirement_data.get("normalized_size_and_use", {}).get("size", {}).get("min_sq_ft", "N/A")
    req_max_size_sqft = requirement_data.get("normalized_size_and_use", {}).get("size", {}).get("max_sq_ft", "N/A")

    # ── REQUIREMENT: site area ────────────────────────────────────────────────
    req_site_area_raw_text = requirement_data.get("normalized_size_and_use", {}).get("site_area", {}).get("raw_text", "N/A")
    req_site_area_required = requirement_data.get("normalized_size_and_use", {}).get("site_area", {}).get("required", False)
    req_target_site_area_sqft = requirement_data.get("normalized_size_and_use", {}).get("site_area", {}).get("target_sq_ft", "N/A")
    req_min_site_area_sqft = requirement_data.get("normalized_size_and_use", {}).get("site_area", {}).get("min_sq_ft", "N/A")
    req_max_site_area_sqft = requirement_data.get("normalized_size_and_use", {}).get("site_area", {}).get("max_sq_ft", "N/A")

    # ── REQUIREMENT: outdoor space ────────────────────────────────────────────
    req_outdoor_space_raw_text = requirement_data.get("normalized_size_and_use", {}).get("outdoor_space", {}).get("raw_text", "N/A")
    req_outdoor_space_required = requirement_data.get("normalized_size_and_use", {}).get("outdoor_space", {}).get("required", False)
    req_target_outdoor_space_sqft = requirement_data.get("normalized_size_and_use", {}).get("outdoor_space", {}).get("target_sq_ft", "N/A")
    req_min_outdoor_space_sqft = requirement_data.get("normalized_size_and_use", {}).get("outdoor_space", {}).get("min_sq_ft", "N/A")
    req_max_outdoor_space_sqft = requirement_data.get("normalized_size_and_use", {}).get("outdoor_space", {}).get("max_sq_ft", "N/A")

    # ── REQUIREMENT: parking ──────────────────────────────────────────────────
    req_parking_raw_text = requirement_data.get("normalized_size_and_use", {}).get("parking", {}).get("raw_text", "N/A")
    req_parking_spaces_required = requirement_data.get("normalized_size_and_use", {}).get("parking", {}).get("required", False)
    req_target_parking_spaces = requirement_data.get("normalized_size_and_use", {}).get("parking", {}).get("target_spaces", "N/A")
    req_min_parking_spaces = requirement_data.get("normalized_size_and_use", {}).get("parking", {}).get("min_spaces", "N/A")
    req_max_parking_spaces = requirement_data.get("normalized_size_and_use", {}).get("parking", {}).get("max_spaces", "N/A")
    req_parking_soft_constraints = requirement_data.get("normalized_size_and_use", {}).get("parking", {}).get("soft_constraints", [])

    # ── REQUIREMENT: use class ────────────────────────────────────────────────
    req_use_class_raw_text = requirement_data.get("normalized_size_and_use", {}).get("use_class", {}).get("raw_text", "N/A")
    req_use_class_is_specified = requirement_data.get("normalized_size_and_use", {}).get("use_class", {}).get("is_specified", False)
    req_accepted_use_classes = requirement_data.get("normalized_size_and_use", {}).get("use_class", {}).get("accepted_use_classes", [])
    req_excluded_use_classes = requirement_data.get("normalized_size_and_use", {}).get("use_class", {}).get("excluded_use_classes", [])

    # ── REQUIREMENT: location ─────────────────────────────────────────────────
    req_location_raw_text = requirement_data.get("location_raw_text", "N/A")
    req_normalised_target_locations = requirement_data.get("normalized_location", {}).get("target_locations", [])
    req_normalised_spatial_constraints = requirement_data.get("normalized_location", {}).get("spatial_constraints", [])
    req_normalised_site_requirements = requirement_data.get("normalized_location", {}).get("site_requirements", [])
    req_normalised_distance_constraints = requirement_data.get("normalized_location", {}).get("distance_constraints", [])
    req_normalised_ambiguities = requirement_data.get("normalized_location", {}).get("ambiguities", [])

    # ── PROPERTY: top-level fields ────────────────────────────────────────────
    prop_id = property_data.get("id", "N/A")
    prop_source = property_data.get("source", "N/A")
    prop_listing_id = property_data.get("listing_id", "N/A")
    prop_full_address = property_data.get("full_address", "N/A")
    prop_postal_code = property_data.get("postal_code", "N/A")
    prop_sector = property_data.get("sector", "N/A")
    prop_sub_sector = property_data.get("sub_sector", "N/A")
    prop_transaction_type = property_data.get("transaction_type", "N/A")
    prop_tenure = property_data.get("tenure", "N/A")
    prop_price = property_data.get("price", "N/A")
    prop_status = property_data.get("status", "N/A")
    prop_website_url = property_data.get("website_url", "N/A")

    # ── PROPERTY: size & parking ──────────────────────────────────────────────
    prop_size_sqft = property_data.get("property_size_sqft", "N/A")
    prop_parking = property_data.get("parking", "N/A")

    # ── PROPERTY: location ────────────────────────────────────────────────────
    prop_latitude = property_data.get("latitude", "N/A")
    prop_longitude = property_data.get("longitude", "N/A")

    # ── PROPERTY: raw listing text ────────────────────────────────────────────
    prop_description = property_data.get("raw_data", {}).get("description", "N/A")
    prop_key_features = property_data.get("raw_data", {}).get("key_features", "N/A")
    prop_size_acre = property_data.get("raw_data", {}).get("property_size_acre", "N/A")
    prop_gov_region = property_data.get("raw_data", {}).get("gov_region", "N/A")

    # ── PROPERTY: normalized data ─────────────────────────────────────────────
    prop_address_fields = property_data.get("normalized_data", {}).get("address_fields", [])
    prop_norm_size_sqft = property_data.get("normalized_data", {}).get("property_size_sqft", "N/A")
    prop_norm_tenure = property_data.get("normalized_data", {}).get("tenure", "N/A")
    prop_norm_parking = property_data.get("normalized_data", {}).get("parking", "N/A")

    # ─────────────────────────────────────────────────────────────────────────
    operator_req_strings = []
    property_req_strings = []

    if criteria_group == "location":
        # REQUIREMENT DATA
        operator_req_strings.append(f"requirement_operator: {req_operator}")
        operator_req_strings.append(f"requirement_sector: {req_sector}")
        operator_req_strings.append(f"requirement_sub_sector: {req_sub_sector}")
        operator_req_strings.append(f"requirement_location_raw_text: {req_location_raw_text}")
        operator_req_strings.append(f"requirement_normalized_target_locations: {json.dumps(req_normalised_target_locations, indent=4)}")
        operator_req_strings.append(f"requirement_normalised_spatial_constraints: {json.dumps(req_normalised_spatial_constraints, indent=4)}")
        operator_req_strings.append(f"requirement_normalised_site_requirements: {json.dumps(req_normalised_site_requirements, indent=4)}")
        operator_req_strings.append(f"requirement_normalised_distance_constraints: {json.dumps(req_normalised_distance_constraints, indent=4)}")
        operator_req_strings.append(f"requirement_normalised_ambiguities: {json.dumps(req_normalised_ambiguities, indent=4)}")

        # PROPERTY DATA
        property_req_strings.append(f"property_full_address: {prop_full_address}")
        property_req_strings.append(f"property_postal_code: {prop_postal_code}")
        property_req_strings.append(f"property_gov_region: {prop_gov_region}")
        property_req_strings.append(f"property_latitude: {prop_latitude}")
        property_req_strings.append(f"property_longitude: {prop_longitude}")
        property_req_strings.append(f"property_address_fields: {json.dumps(prop_address_fields, indent=4)}")
        property_req_strings.append(f"property_description: {prop_description}")
        property_req_strings.append(f"property_key_features: {prop_key_features}")

    elif criteria_group == "building_and_space":
        # REQUIREMENT DATA
        operator_req_strings.append(f"requirement_operator: {req_operator}")
        operator_req_strings.append(f"requirement_sector: {req_sector}")
        operator_req_strings.append(f"requirement_sub_sector: {req_sub_sector}")
        operator_req_strings.append(f"requirement_building_type: {req_building_type}")
        operator_req_strings.append(f"requirement_size_raw_text: {req_size_raw_text}")
        operator_req_strings.append(f"requirement_size_required: {req_size_required}")
        operator_req_strings.append(f"requirement_target_size_sqft: {req_target_size_sqft}")
        operator_req_strings.append(f"requirement_min_size_sqft: {req_min_size_sqft}")
        operator_req_strings.append(f"requirement_max_size_sqft: {req_max_size_sqft}")
        operator_req_strings.append(f"requirement_site_area_raw_text: {req_site_area_raw_text}")
        operator_req_strings.append(f"requirement_site_area_required: {req_site_area_required}")
        operator_req_strings.append(f"requirement_target_site_area_sqft: {req_target_site_area_sqft}")
        operator_req_strings.append(f"requirement_min_site_area_sqft: {req_min_site_area_sqft}")
        operator_req_strings.append(f"requirement_max_site_area_sqft: {req_max_site_area_sqft}")
        operator_req_strings.append(f"requirement_outdoor_space_raw_text: {req_outdoor_space_raw_text}")
        operator_req_strings.append(f"requirement_outdoor_space_required: {req_outdoor_space_required}")
        operator_req_strings.append(f"requirement_target_outdoor_space_sqft: {req_target_outdoor_space_sqft}")
        operator_req_strings.append(f"requirement_min_outdoor_space_sqft: {req_min_outdoor_space_sqft}")
        operator_req_strings.append(f"requirement_max_outdoor_space_sqft: {req_max_outdoor_space_sqft}")
        operator_req_strings.append(f"requirement_parking_raw_text: {req_parking_raw_text}")
        operator_req_strings.append(f"requirement_parking_spaces_required: {req_parking_spaces_required}")
        operator_req_strings.append(f"requirement_target_parking_spaces: {req_target_parking_spaces}")
        operator_req_strings.append(f"requirement_min_parking_spaces: {req_min_parking_spaces}")
        operator_req_strings.append(f"requirement_max_parking_spaces: {req_max_parking_spaces}")
        operator_req_strings.append(f"requirement_parking_soft_constraints: {json.dumps(req_parking_soft_constraints, indent=4)}")

        # PROPERTY DATA
        property_req_strings.append(f"property_size_sqft: {prop_size_sqft}")
        property_req_strings.append(f"property_size_acre: {prop_size_acre}")
        property_req_strings.append(f"property_parking: {prop_parking}")
        property_req_strings.append(f"property_sector: {prop_sector}")
        property_req_strings.append(f"property_sub_sector: {prop_sub_sector}")
        property_req_strings.append(f"property_description: {prop_description}")
        property_req_strings.append(f"property_key_features: {prop_key_features}")

    elif criteria_group == "planning_and_legal":
        # REQUIREMENT DATA
        operator_req_strings.append(f"requirement_operator: {req_operator}")
        operator_req_strings.append(f"requirement_sector: {req_sector}")
        operator_req_strings.append(f"requirement_sub_sector: {req_sub_sector}")
        operator_req_strings.append(f"requirement_use_class_raw_text: {req_use_class_raw_text}")
        operator_req_strings.append(f"requirement_use_class_is_specified: {req_use_class_is_specified}")
        operator_req_strings.append(f"requirement_accepted_use_classes: {json.dumps(req_accepted_use_classes, indent=4)}")
        operator_req_strings.append(f"requirement_excluded_use_classes: {json.dumps(req_excluded_use_classes, indent=4)}")
        operator_req_strings.append(f"requirement_freehold_leasehold: {req_freehold_leasehold}")

        # PROPERTY DATA
        property_req_strings.append(f"property_sector: {prop_sector}")
        property_req_strings.append(f"property_sub_sector: {prop_sub_sector}")
        property_req_strings.append(f"property_tenure: {prop_tenure}")
        property_req_strings.append(f"property_transaction_type: {prop_transaction_type}")
        property_req_strings.append(f"property_status: {prop_status}")
        property_req_strings.append(f"property_description: {prop_description}")
        property_req_strings.append(f"property_key_features: {prop_key_features}")

    elif criteria_group == "others":
        # REQUIREMENT DATA
        operator_req_strings.append(f"requirement_operator: {req_operator}")
        operator_req_strings.append(f"requirement_sector: {req_sector}")
        operator_req_strings.append(f"requirement_sub_sector: {req_sub_sector}")
        operator_req_strings.append(f"requirement_building_type: {req_building_type}")
        operator_req_strings.append(f"requirement_servicing: {req_servicing}")
        operator_req_strings.append(f"requirement_freehold_leasehold: {req_freehold_leasehold}")

        # PROPERTY DATA
        property_req_strings.append(f"property_sector: {prop_sector}")
        property_req_strings.append(f"property_sub_sector: {prop_sub_sector}")
        property_req_strings.append(f"property_tenure: {prop_tenure}")
        property_req_strings.append(f"property_transaction_type: {prop_transaction_type}")
        property_req_strings.append(f"property_status: {prop_status}")
        property_req_strings.append(f"property_price: {prop_price}")
        property_req_strings.append(f"property_description: {prop_description}")
        property_req_strings.append(f"property_key_features: {prop_key_features}")

    # ── BUILD THE FINAL PROMPT STRING ─────────────────────────────────────────
    operator_section = "\n".join(operator_req_strings)
    property_section = "\n".join(property_req_strings)

    prompt = f"""OPERATOR REQUIREMENT:
    {operator_section}

    PROPERTY DATA:
    {property_section}"""

    return prompt


# ==============================================================================
# SCORING HELPERS
# ==============================================================================

def calculate_weighted_score(prop_dict: dict[str, Any], weights: dict[str, float]) -> float:
    """
    Calculates a weighted score based on individual category scores and their corresponding weights.

    Args:
        prop_dict (dict[str, Any]): A dictionary containing property data including score data.
        weights (dict[str, float]): A dictionary containing the weight for each category. 
            The keys should match those in score_dict.

    Returns:
        float: The final weighted score normalized to a 0-10 scale.
    """
    
    score_dict = {
        "locality_fit_score": prop_dict.get("locality_fit_score", 0),
        "micro_location_fit_score": prop_dict.get("micro_location_fit_score", 0),
        "transport_proximity_fit_score": prop_dict.get("transport_proximity_fit_score", 0),
        "demand_signal_fit_score": prop_dict.get("demand_signal_fit_score", 0),
        "property_size_fit_score": prop_dict.get("property_size_fit_score", 0),
        "outside_space_fit_score": prop_dict.get("outside_space_fit_score", 0),
        "site_footprint_fit_score": prop_dict.get("site_footprint_fit_score", 0),
        "parking_space_fit_score": prop_dict.get("parking_space_fit_score", 0),
        "building_type_fit_score": prop_dict.get("building_type_fit_score", 0),
        "use_class_fit_score": prop_dict.get("use_class_fit_score", 0),
        "planning_restriction_fit_score": prop_dict.get("planning_restriction_fit_score", 0),
        "current_use_fit_score": prop_dict.get("current_use_fit_score", 0),
        "occupational_status_fit_score": prop_dict.get("occupational_status_fit_score", 0),
        "conversion_complexity_fit_score": prop_dict.get("conversion_complexity_fit_score", 0)
    }

    weighted_total = sum(score_dict[key] * weights[key] for key in weights)
    total_weight = sum(weights.values())

    final_score = (weighted_total / total_weight) * 10
    final_score = round(final_score, 2)
    return final_score
    

def calculate_final_score(task_id: int, weights: dict[str, float]):
    try:
        scores = get_matching_scores_by_task_id(task_id)
        if not scores:
            return None
        
        for score in scores:
            hard_gate_passed = score["hard_gate_passed"]
            is_success = score["success"]
            if not hard_gate_passed or not is_success:
                continue

            row_id = score["id"]

            score_dict = {
                "locality_fit_score": score["locality_fit_score"],
                "micro_location_fit_score": score["micro_location_fit_score"],
                "transport_proximity_fit_score": score["transport_proximity_fit_score"],
                "demand_signal_fit_score": score["demand_signal_fit_score"],
                "property_size_fit_score": score["property_size_fit_score"],
                "outside_space_fit_score": score["outside_space_fit_score"],
                "site_footprint_fit_score": score["site_footprint_fit_score"],
                "parking_space_fit_score": score["parking_space_fit_score"],
                "building_type_fit_score": score["building_type_fit_score"],
                "use_class_fit_score": score["use_class_fit_score"],
                "planning_restriction_fit_score": score["planning_restriction_fit_score"],
                "current_use_fit_score": score["current_use_fit_score"],
                "occupational_status_fit_score": score["occupational_status_fit_score"],
                "conversion_complexity_fit_score": score["conversion_complexity_fit_score"],
            }
            
            weighted_total = sum(score_dict[key] * weights[key] for key in weights)
            total_weight = sum(weights.values())

            final_score = (weighted_total / total_weight) * 10
            final_score = round(final_score, 2)
            #result = update_final_score(row_id, final_score)
    except Exception as e:
        print(f"Error calculating final score for task_id {task_id}: {e}")
        return None



if __name__ == "__main__":
    pass
