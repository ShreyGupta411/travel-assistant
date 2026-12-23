"""Settings from environment variables. Nothing environment-specific is hard-coded."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
REGISTRY_DIR = Path(__file__).parent / "registry"

STATIC_NOTICE = "Using Available Sources instead of Live data"
TRAFFIC_NOTICE = "Road travel times use traffic data. Fares and other times are estimates."


@dataclass(frozen=True)
class Settings:
    # static: no paid or metered service is ever called. hybrid: live where configured, static otherwise.
    data_mode: str = os.getenv("DATA_MODE", "static")
    city: str = os.getenv("CITY", "delhi")
    osrm_car_url: str = os.getenv("OSRM_CAR_URL", "")
    osrm_foot_url: str = os.getenv("OSRM_FOOT_URL", "")
    osrm_twowheeler_url: str = os.getenv("OSRM_TWOWHEELER_URL", "")
    otp_url: str = os.getenv("OTP_URL", "")
    geocoder_url: str = os.getenv("GEOCODER_URL", "")
    place_names_path: str = os.getenv("PLACE_NAMES_PATH", "")   # fuzzy search names, see infra/geocoder
    # Date of the OpenStreetMap extract the OSRM graphs were built from, shown in provenance.
    routing_data_as_of: str = os.getenv("ROUTING_DATA_AS_OF", "")
    # Date the GTFS feeds behind OpenTripPlanner were fetched (infra/otp/data/gtfs.as_of).
    transit_data_as_of: str = os.getenv("TRANSIT_DATA_AS_OF", "")
    database_url: str = os.getenv("DATABASE_URL", "")
    redis_url: str = os.getenv("REDIS_URL", "")
    # Traffic times (stage 4). Used only when data_mode is hybrid or live.
    tomtom_api_key: str = field(default=os.getenv("TOMTOM_API_KEY", ""), repr=False)
    tomtom_url: str = os.getenv("TOMTOM_URL") or "https://api.tomtom.com"
    timezone: str = "Asia/Kolkata"


settings = Settings()
