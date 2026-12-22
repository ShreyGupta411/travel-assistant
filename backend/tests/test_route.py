"""Route agent: each road mode is measured on its own OSRM profile, with a safe fallback."""
import dataclasses

import httpx
import pytest

from app.agents import route
from app.agents.context import build_context
from app.core.schemas import Limits, Mode, Point, TripRequest
from app.data import load_city

CP = Point(lat=28.6315, lng=77.2167)
NOIDA = Point(lat=28.5708, lng=77.3261)
URLS = {"car": "http://car", "foot": "http://foot", "twowheeler": "http://tw"}
KM = {"car": 18.0, "foot": 15.0, "twowheeler": 16.5}


@pytest.fixture
def osrm(monkeypatch):
    calls = []

    def fake_get(url, params=None, timeout=None):
        profile = next(p for p, base in URLS.items() if url.startswith(base + "/"))
        calls.append(profile)
        return httpx.Response(200, json={"routes": [{"distance": KM[profile] * 1000}]},
                              request=httpx.Request("GET", url))

    settings = dataclasses.replace(route.settings, osrm_car_url=URLS["car"], osrm_foot_url=URLS["foot"],
                                   osrm_twowheeler_url=URLS["twowheeler"], routing_data_as_of="2026-12-21")
    monkeypatch.setattr(route, "settings", settings)
    monkeypatch.setattr(route.httpx, "get", fake_get)
    return calls


def _cands(origin=CP, dest=NOIDA):
    data = load_city("delhi")
    req = TripRequest(origin=origin, destination=dest,
                      limits=Limits(cost_max=500, time_max_min=90, comfort_min=0.3))
    return route.candidates(req, build_context(req, data, None), data)


def test_each_mode_uses_its_osrm_profile(osrm):
    cands, prov = _cands()
    by_id = {c.id: c for c in cands}
    assert by_id["cab_direct"].legs[0].distance_km == KM["car"]
    assert by_id["auto_direct"].legs[0].distance_km == KM["car"]
    assert by_id["bike_taxi_direct"].legs[0].distance_km == KM["twowheeler"]
    assert by_id["bike_taxi_direct"].provenance[0].source == "osrm:twowheeler"
    assert prov.as_of == "2026-12-21" and prov.confidence == "cached"
    assert osrm.count("car") == 1, "one OSRM call per profile per request"


def test_short_trip_walk_uses_foot_profile(osrm):
    near = Point(lat=28.6400, lng=77.2200)
    KM_FOOT = KM["foot"]
    KM["car"], KM["foot"] = 1.5, 1.2
    try:
        cands, _ = _cands(CP, near)
        walk = next(c for c in cands if c.id == "walk_direct")
        assert walk.legs[0].mode == Mode.walk and walk.legs[0].distance_km == 1.2
    finally:
        KM["car"], KM["foot"] = 18.0, KM_FOOT


def test_falls_back_when_osrm_is_down(monkeypatch):
    def down(*a, **k):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(route, "settings", dataclasses.replace(route.settings, osrm_car_url="http://car"))
    monkeypatch.setattr(route.httpx, "get", down)
    cands, prov = _cands()
    assert prov.confidence == "inferred"
    assert all(c.legs for c in cands)
