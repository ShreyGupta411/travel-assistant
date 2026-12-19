"""Settings from environment variables. Nothing environment-specific is hard-coded."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
REGISTRY_DIR = Path(__file__).parent / "registry"

STATIC_NOTICE = "Using Available Sources instead of Live data"


@dataclass(frozen=True)
class Settings:
    data_mode: str = os.getenv("DATA_MODE", "static")
    city: str = os.getenv("CITY", "delhi")
    osrm_car_url: str = os.getenv("OSRM_CAR_URL", "")
    osrm_foot_url: str = os.getenv("OSRM_FOOT_URL", "")
    osrm_twowheeler_url: str = os.getenv("OSRM_TWOWHEELER_URL", "")
    otp_url: str = os.getenv("OTP_URL", "")
    database_url: str = os.getenv("DATABASE_URL", "")
    redis_url: str = os.getenv("REDIS_URL", "")
    timezone: str = "Asia/Kolkata"


settings = Settings()
