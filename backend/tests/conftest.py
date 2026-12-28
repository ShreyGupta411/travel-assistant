"""Tests never reach TomTom: whatever .env or the shell says, traffic starts switched off. Tests
that switch it on replace httpx.get with a fake first."""
import dataclasses

import pytest

from app.agents import traffic


@pytest.fixture(autouse=True)
def no_real_traffic_calls(monkeypatch):
    monkeypatch.setattr(traffic, "settings", dataclasses.replace(
        traffic.settings, data_mode="static", tomtom_api_key="", tomtom_url="http://tomtom.invalid"))
