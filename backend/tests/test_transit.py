"""Transit from OpenTripPlanner: journeys become candidates, timetable times and one metro fare per
journey are used, vetoes reach the OTP query, and any OTP failure falls back to heuristic legs."""
import dataclasses
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.agents import estimates, route, transit
from app.agents.context import build_context
from app.core.schemas import Limits, Mode, Point, TripRequest, WeatherInput
from app.data import load_city

TZ = ZoneInfo("Asia/Kolkata")
OFFPEAK = datetime(2026, 12, 22, 14, 0, tzinfo=TZ)
HAUZ_KHAS = Point(lat=28.5494, lng=77.2001)
NOIDA = Point(lat=28.5708, lng=77.3261)


def _leg(mode, km, minutes, frm, to, short=None, long=None, f=(28.55, 77.20), t=(28.57, 77.32)):
    return {"mode": mode, "distance": km * 1000, "duration": minutes * 60,
            "from": {"name": frm, "lat": f[0], "lon": f[1]}, "to": {"name": to, "lat": t[0], "lon": t[1]},
            "route": {"shortName": short, "longName": long} if short or long else None}


# Hauz Khas -> Noida: walk 1.4 km, Magenta line, Blue line interchange, short walk.
METRO = {"duration": 3600, "legs": [
    _leg("WALK", 1.4, 18, "Origin", "Hauz Khas"),
    _leg("SUBWAY", 9.0, 15, "Hauz Khas", "Botanical Garden", "M_JB", "MAGENTA_Janak Puri West to Botanical Garden"),
    _leg("WALK", 0.2, 3, "Botanical Garden", "Botanical Garden"),
    _leg("SUBWAY", 2.0, 4, "Botanical Garden", "Noida Sec -18", "B_DN", "BLUE_Dwarka Sector - 21 to Noida Electronic City"),
    _leg("WALK", 0.03, 1, "Noida Sec -18", "Destination"),
]}
BUS = {"duration": 4000, "legs": [
    _leg("WALK", 0.3, 4, "Origin", "IIT Gate"),
    _leg("BUS", 17.0, 55, "IIT Gate", "Sector 18", "507UP"),
    _leg("WALK", 0.4, 5, "Sector 18", "Destination"),
]}


@pytest.fixture
def otp(monkeypatch):
    calls = []

    def fake_post(url, json=None, timeout=None):
        modes = [m["mode"] for m in json["variables"]["modes"]]
        calls.append(modes)
        its = [METRO, BUS] if "SUBWAY" in modes else [BUS]
        if "SUBWAY" not in modes and "BUS" not in modes:
            its = []
        return httpx.Response(200, json={"data": {"plan": {"itineraries": its}}},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(transit, "settings", dataclasses.replace(transit.settings, otp_url="http://otp",
                                                                transit_data_as_of="2026-12-21"))
    monkeypatch.setattr(transit.httpx, "post", fake_post)
    return calls


def _plan_inputs(**kw):
    data = load_city("delhi")
    req = TripRequest(origin=HAUZ_KHAS, destination=NOIDA,
                      limits=Limits(cost_max=500, time_max_min=120, comfort_min=0.3), **kw)
    return req, build_context(req, data, OFFPEAK), data


def test_otp_journeys_replace_heuristic_legs(otp):
    req, ctx, data = _plan_inputs()
    cands, _ = route.candidates(req, ctx, data)
    by_id = {c.id: c for c in cands}
    assert "metro_walk" not in by_id and "bus" not in by_id
    metro = by_id["transit_1"]
    assert metro.label == "Walk + Metro (Magenta line) + Walk + Metro (Blue line)"
    assert all(not l.heuristic for l in metro.legs)
    assert [l.mode for l in metro.legs][-1] == Mode.metro, "tiny walk at the end is dropped"
    assert metro.provenance[0].source.startswith("otp") and metro.provenance[0].as_of == "2026-12-21"
    assert by_id["transit_2"].legs[1].line == "507"


def test_long_walk_gets_auto_variant(otp):
    req, ctx, data = _plan_inputs()
    cands, _ = route.candidates(req, ctx, data)
    auto = next(c for c in cands if c.id == "transit_auto")
    assert auto.legs[0].mode == Mode.auto and auto.legs[0].to_name == "Hauz Khas"


def test_scheduled_time_and_one_metro_fare(otp):
    req, ctx, data = _plan_inputs()
    cands, _ = route.candidates(req, ctx, data)
    metro = estimates.enrich(next(c for c in cands if c.id == "transit_1"), ctx, data, 1)
    m1, m2 = [l for l in metro.legs if l.mode == Mode.metro]
    assert m1.cost.low == estimates._slab(11.0, data["fares"]["metro_slabs_km"]), "one fare on 9 + 2 km"
    assert m2.cost.low == 0
    wait = data["wait_min"]["metro"]
    s = data["speeds"]["metro_spread"]
    assert m1.time_min.low == pytest.approx(15 * (1 - s) + wait[0])


def test_rain_veto_is_not_sent_to_otp_but_metro_closed_at_night_is(otp):
    req, ctx, data = _plan_inputs(weather=WeatherInput(raining=True))
    route.candidates(req, ctx, data)
    assert "SUBWAY" in otp[0] and "BUS" in otp[0]
    otp.clear()
    data = load_city("delhi")
    late = build_context(req, data, datetime(2026, 12, 22, 23, 30, tzinfo=TZ))
    cands, _ = route.candidates(req, late, data)
    assert all("SUBWAY" not in q and "BUS" not in q for q in otp)
    assert not any(l.mode in (Mode.metro, Mode.bus) for c in cands for l in c.legs)


def test_otp_down_falls_back_to_heuristic(monkeypatch):
    def down(*a, **k):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(transit, "settings", dataclasses.replace(transit.settings, otp_url="http://otp"))
    monkeypatch.setattr(transit.httpx, "post", down)
    req, ctx, data = _plan_inputs()
    cands, _ = route.candidates(req, ctx, data)
    ids = {c.id for c in cands}
    assert {"metro_walk", "bus"} <= ids


def test_metro_then_bike_taxi_leaves_at_the_best_station():
    # Gurgaon -> Noida: walk 1.4 km, Yellow line IFFCO Chowk -> INA through Saket and AIIMS.
    yellow = _leg("SUBWAY", 30.0, 40, "IFFCO Chowk", "Dilli Haat - INA", "Y", "YELLOW_Samaypur Badli to Huda City Centre", t=(3.0, 3.0))
    yellow["startTime"] = 0
    yellow["intermediatePlaces"] = [
        {"name": "Saket", "lat": 1.0, "lon": 1.0, "arrivalTime": 20 * 60000},
        {"name": "AIIMS", "lat": 2.0, "lon": 2.0, "arrivalTime": 32 * 60000},
    ]
    walk = _leg("WALK", 1.4, 18, "Origin", "IFFCO Chowk")
    walk["startTime"] = 0
    it = {"legs": [walk, yellow, _leg("WALK", 6.0, 80, "Dilli Haat - INA", "Destination")]}
    road = {1.0: 25.0, 2.0: 12.0, 3.0: 11.0, HAUZ_KHAS.lat: 33.0}  # km to the destination from Saket,
                                                                  # AIIMS, INA and the origin

    def road_km(points, to, mode):
        return [road.get(p.lat, 99.0) for p in points]

    out = transit._mixed(it, HAUZ_KHAS, NOIDA, [Mode.bike_taxi], road_km, lambda km, mode: km * 2.5)
    (_, legs), = out
    assert [l.mode for l in legs] == [Mode.walk, Mode.metro, Mode.bike_taxi], "a 1.4 km walk is kept"
    # Saket 20 + 62.5, AIIMS 32 + 30, INA 40 + 27.5: getting off at AIIMS wins by a little.
    assert legs[1].to_name == "AIIMS" and legs[1].scheduled_min == 32 and legs[1].distance_km == 24.0
    assert legs[2].from_name == "AIIMS" and legs[2].distance_km == 12.0
    assert transit._label(legs) == "Walk + Metro (Yellow line) + Bike taxi"

    road[1.0] = road[2.0] = road[3.0] = 2.0                # every stop is close: nothing to do
    assert transit._mixed(it, HAUZ_KHAS, NOIDA, [Mode.bike_taxi], road_km, lambda km, mode: km * 2.5) == []
    road.update({1.0: 4.3, 2.0: 4.5, 3.0: 4.4, HAUZ_KHAS.lat: 4.2})   # short trip: the metro saves no road
    assert transit._mixed(it, HAUZ_KHAS, NOIDA, [Mode.bike_taxi], road_km, lambda km, mode: km * 2.5) == []
