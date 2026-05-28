"""Data schemas for structured extraction of operator requirements from unstructured queries.

This module defines Pydantic schemas used by AI agents to parse and normalize 
unstructured tenant/operator search requirements into structured formats, covering:
1. Geographic target locations and spatial constraints.
2. Size, parking, and zoning (use class) requirements.
"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional, Union
from pydantic import BaseModel, Field


# =====================================================================
# SECTION 1: GLOBAL & GEOGRAPHIC SCHEMAS
# =====================================================================

class BoundingBox(BaseModel):
    """Geographic bounding box represented by minimum and maximum latitude/longitude coordinates."""

    min_lat: float = Field(description="Minimum latitude boundary in decimal degrees.")
    max_lat: float = Field(description="Maximum latitude boundary in decimal degrees.")
    min_lng: float = Field(description="Minimum longitude boundary in decimal degrees.")
    max_lng: float = Field(description="Maximum longitude boundary in decimal degrees.")


# =====================================================================
# SECTION 2: LOCATION EXTRACTION SCHEMAS
# =====================================================================

class TargetLocation(BaseModel):
    """Detailed geographic search location extraction schema."""

    query: str = Field(
        description="The original search query for the location.",
    )
    display_name: Optional[str] = Field(
        default=None,
        description="Friendly formatted display name of the location.",
    )
    address: Optional[Union[str, Dict]] = Field(
        default=None,
        description="Structured address dictionary or raw address string.",
    )
    category: Optional[str] = Field(
        default=None,
        description="Category classification of the location (e.g., city, county, landmark).",
    )
    location_type: Optional[str] = Field(
        default=None,
        alias="type",
        description="The specific type classification of the location.",
    )
    latitude: Optional[float] = Field(
        default=None,
        description="Decimal latitude coordinate.",
    )
    longitude: Optional[float] = Field(
        default=None,
        description="Decimal longitude coordinate.",
    )
    bounding_box: Optional[BoundingBox] = Field(
        default=None,
        description="Bounding box coordinates for location boundaries.",
    )
    approx_radius_meters: Optional[float] = Field(
        default=None,
        description="Approximate search radius around the coordinate in meters.",
    )
    radius_source: Literal[
        "explicit_distance_constraint", 
        "estimated_from_travel_time", 
        "none"
    ] = Field(
        default="none",
        description="How the radius constraint was derived.",
    )
    confidence: float = Field(
        ge=0,
        le=1,
        description="Confidence score between 0 and 1 indicating location extraction accuracy.",
    )


class DistanceConstraint(BaseModel):
    """Represents a spatial distance limit or travel time constraint relative to a target location."""

    text: str = Field(
        description="The raw text describing the distance requirement or limit.",
    )
    value: Optional[float] = Field(
        default=None,
        description="Numeric distance value extracted from the text.",
    )
    unit: Optional[str] = Field(
        default=None,
        description="Distance unit of measurement (e.g., miles, km, minutes).",
    )
    approx_radius_meters: Optional[float] = Field(
        default=None,
        description="Converted equivalent distance in meters for spatial calculations.",
    )
    target_location_query: Optional[str] = Field(
        default=None,
        description="Associated target location query string to which this constraint applies.",
    )


class SpatialConstraint(BaseModel):
    """Represents qualitative or relative spatial constraints (e.g., near, next to, outside of)."""

    constraint_type: str = Field(
        alias="type",
        description="The nature of the constraint (e.g., proximity, avoidance, relative layout).",
    )
    target: str = Field(
        description="The targeted location or landmark for the spatial relationship.",
    )
    text: str = Field(
        description="The raw text describing the spatial constraint.",
    )


class LocationExtractionSchema(BaseModel):
    """Root container schema for fully extracted location, spatial, and site requirements."""

    raw_text: str = Field(
        description="The original unstructured source text input.",
    )
    target_locations: List[TargetLocation] = Field(
        description="Extracted geographic target locations.",
    )
    distance_constraints: List[DistanceConstraint] = Field(
        description="Extracted distance limits and travel time constraints.",
    )
    spatial_constraints: List[SpatialConstraint] = Field(
        description="Qualitative spatial constraints (e.g., proximity to landmarks).",
    )
    site_requirements: List[str] = Field(
        description="Extracted descriptive requirements for the site/location environment.",
    )
    ambiguities: List[str] = Field(
        description="List of ambiguous location terms or unclear specifications.",
    )
    may_needs_human_review: bool = Field(
        description="Flag indicating if the extraction may require human inspection/clarification.",
    )


# =====================================================================
# SECTION 3: SIZE, USE, & PARKING SCHEMAS
# =====================================================================

class AreaRequirement(BaseModel):
    """Defines area dimension requirements (e.g. building footprint, site size, or outdoor space)."""

    raw_text: Optional[str] = Field(
        default=None,
        description="The raw extracted text stating the area requirement.",
    )
    required: bool = Field(
        description="Flag indicating whether an area restriction is explicitly required.",
    )
    min_sq_ft: Optional[float] = Field(
        default=None,
        description="Minimum acceptable area in square feet.",
    )
    max_sq_ft: Optional[float] = Field(
        default=None,
        description="Maximum acceptable area in square feet.",
    )
    target_sq_ft: Optional[float] = Field(
        default=None,
        description="Optimal or target area in square feet.",
    )
    confidence: float = Field(
        description="Confidence score for the area requirement extraction.",
    )


class UseClassRequirement(BaseModel):
    """Defines planning use class parameters and zoning requirements."""

    raw_text: Optional[str] = Field(
        default=None,
        description="Raw extracted text specifying the planning or zoning use classes.",
    )
    is_specified: bool = Field(
        description="Flag indicating if any use class is explicitly stated.",
    )
    accepted_use_classes: List[str] = Field(
        description="List of allowed planning use classes.",
    )
    excluded_use_classes: List[str] = Field(
        description="List of explicitly banned planning use classes.",
    )
    confidence: float = Field(
        description="Confidence score for the use class requirement extraction.",
    )


class ParkingRequirement(BaseModel):
    """Defines parking provisions and constraints."""

    raw_text: Optional[str] = Field(
        default=None,
        description="Raw text describing the parking criteria.",
    )
    required: bool = Field(
        description="Flag indicating if parking space is explicitly required.",
    )
    min_spaces: Optional[int] = Field(
        default=None,
        description="Minimum number of parking spaces required.",
    )
    max_spaces: Optional[int] = Field(
        default=None,
        description="Maximum number of parking spaces allowed.",
    )
    target_spaces: Optional[int] = Field(
        default=None,
        description="Optimal or targeted number of parking spaces.",
    )
    soft_constraints: List[str] = Field(
        description="List of non-hard constraints (e.g., 'prefer on-site', 'good access').",
    )
    confidence: float = Field(
        description="Confidence score for the parking requirement extraction.",
    )


class SizeAndUseExtractionSchema(BaseModel):
    """Root container schema for extracted physical dimensions, zoning classes, and parking requirements."""

    size: AreaRequirement = Field(
        description="Indoor property size requirement details.",
    )
    site_area: AreaRequirement = Field(
        description="Total plot or site land area requirement details.",
    )
    outdoor_space: AreaRequirement = Field(
        description="External/outdoor space area requirement details.",
    )
    use_class: UseClassRequirement = Field(
        description="Zoning and operational planning use class requirement details.",
    )
    parking: ParkingRequirement = Field(
        description="Vehicular parking space requirement details.",
    )
