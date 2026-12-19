from __future__ import annotations

from functools import lru_cache
from typing import Any

import yaml

from app.config import DATA_DIR


@lru_cache
def load_city(city: str) -> dict[str, Any]:
    return yaml.safe_load((DATA_DIR / f"{city}.yaml").read_text())
