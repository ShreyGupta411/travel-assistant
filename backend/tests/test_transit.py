"""Transit from OpenTripPlanner: journeys become candidates, timetable times and one metro fare per
journey are used, vetoes reach the OTP query, and any OTP failure falls back to heuristic legs."""
import dataclasses
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.agents import estimates, route, transit
from app.agents.context import build_context
from app.core.schemas import Limits, Mode, Point, RoadTime, TripRequest, WeatherInput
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


def _walk_then_yellow():
    """Gurgaon -> Noida: walk 1.4 km, Yellow line IFFCO Chowk -> INA through Saket and AIIMS, with
    each station's road distance to the destination (keyed by its fake latitude)."""
    yellow = _leg("SUBWAY", 30.0, 40, "IFFCO Chowk", "Dilli Haat - INA", "Y", "YELLOW_Samaypur Badli to Huda City Centre", t=(3.0, 3.0))
    yellow["startTime"] = 0
    yellow["intermediatePlaces"] = [
        {"name": "Saket", "lat": 1.0, "lon": 1.0, "arrivalTime": 20 * 60000},
        {"name": "AIIMS", "lat": 2.0, "lon": 2.0, "arrivalTime": 32 * 60000},
    ]
    walk = _leg("WALK", 1.4, 18, "Origin", "IFFCO Chowk")
    walk["startTime"] = 0
    it = {"legs": [walk, yellow, _leg("WALK", 6.0, 80, "Dilli Haat - INA", "Destination")]}
    return it, {1.0: 25.0, 2.0: 12.0, 3.0: 11.0, HAUZ_KHAS.lat: 33.0}


def test_metro_then_bike_taxi_leaves_at_the_best_station():
    it, road = _walk_then_yellow()

    def exits():
        return transit._exits(0, it, HAUZ_KHAS, NOIDA, Mode.bike_taxi,
                              lambda points, to, mode: [road.get(p.lat, 99.0) for p in points],
                              lambda km, mode: km * 2.5)

    best = min(exits(), key=lambda e: e.score)
    legs = transit._mixed_legs(it, best, HAUZ_KHAS, NOIDA, Mode.bike_taxi)
    assert [l.mode for l in legs] == [Mode.walk, Mode.metro, Mode.bike_taxi], "a 1.4 km walk is kept"
    # Saket 20 + 62.5, AIIMS 32 + 30, INA 40 + 27.5: getting off at AIIMS wins by a little.
    assert legs[1].to_name == "AIIMS" and legs[1].scheduled_min == 32 and legs[1].distance_km == 24.0
    assert legs[2].from_name == "AIIMS" and legs[2].distance_km == 12.0
    assert transit._label(legs) == "Walk + Metro (Yellow line) + Bike taxi"
    # Every step says where it ends; the trip's own ends are left unnamed for the app to fill in.
    assert [(l.from_name, l.to_name) for l in legs] == [
        (None, "IFFCO Chowk"), ("IFFCO Chowk", "AIIMS"), ("AIIMS", None)]
    assert legs[1].end == Point(lat=2.0, lng=2.0) == legs[2].start and legs[2].end == NOIDA

    road[1.0] = road[2.0] = road[3.0] = 2.0                # every stop is close: nothing to do
    assert exits() == []
    road.update({1.0: 4.3, 2.0: 4.5, 3.0: 4.4, HAUZ_KHAS.lat: 4.2})   # short trip: the metro saves no road
    assert exits() == []


def _exit(name, score, ride=0.0):
    return transit._Exit(score, ride, 0, 0, name, Point(lat=1, lng=1), 0, 0, 10, None)


def test_stations_on_the_same_road_are_one_corridor():
    ring, dnd = {(1, 2): 8.0, (2, 3): 2.0}, {(8, 9): 9.0, (2, 3): 2.0}
    exits = [_exit("Saket", 97), _exit("Chhattarpur", 95), _exit("AIIMS", 103), _exit("Green Park", 100),
             _exit("Unroutable", 90), _exit("Far slower", 130)]
    paths = [ring, {**ring, (0, 1): 3.0}, {**dnd, (7, 8): 1.0}, dnd, None, {(50, 51): 5.0}]
    # Best of each road, in order; no path or a hopeless time is never worth a request.
    assert [[e.name for e, _ in g] for g in transit.corridors(exits, paths)] == [
        ["Chhattarpur", "Saket"], ["Green Park", "AIIMS"]]


def test_never_more_corridors_than_the_limit():
    exits = [_exit(str(i), 90 + i) for i in range(6)]
    paths = [{(i * 10, i * 10 + 1): 5.0} for i in range(6)]
    assert [g[0][0].name for g in transit.corridors(exits, paths)] == ["0", "1", "2"][:transit.MAX_CORRIDORS]


@pytest.fixture
def yellow_line(monkeypatch):
    """OTP answers with the Yellow line trip; Saket has its own road, AIIMS and INA share another."""
    it, road = _walk_then_yellow()
    road[HAUZ_KHAS.lat] = 40.0              # long enough for Saket to pass the 70% rule
    monkeypatch.setattr(transit, "settings", dataclasses.replace(transit.settings, otp_url="http://otp"))
    monkeypatch.setattr(transit, "_plan", lambda *a: [it])
    paths = {1.0: {(1, 2): 25.0}, 2.0: {(5, 6): 11.0, (4, 5): 1.0}, 3.0: {(5, 6): 11.0}}
    asked = []

    def run(times=None, slow_road=2.5):
        def exit_times(options):
            asked.append([p.lat for p, _, _ in options])
            return [times.get(p.lat) for p, _, _ in options]
        out = transit.candidates(
            HAUZ_KHAS, NOIDA, OFFPEAK, False, True, False, [Mode.bike_taxi, Mode.auto, Mode.cab],
            lambda points, to, mode: [road.get(p.lat, 99.0) for p in points], lambda km, mode: km * slow_road,
            lambda points: [paths[p.lat] for p in points], exit_times if times is not None else None)
        return {c.id: c.legs for c in out if c.id.startswith("mixed")}
    return run, asked


def test_traffic_chooses_the_exit_station(yellow_line):
    run, asked = yellow_line
    # At 0.8 min/km Saket looks best (20 + 20 against 32 + 9.6 from AIIMS) ...
    assert {l[-1].from_name for l in run(slow_road=0.8).values()} == {"Saket"}
    assert asked == [], "no traffic service: nothing is asked"
    # ... but its road is jammed, so every road mode moves to the other corridor.
    legs = run({1.0: RoadTime(50, 27.0, "live"), 2.0: RoadTime(20, 12.6, "live")}, slow_road=0.8)
    assert asked == [[1.0, 2.0]], "one station per road, not every station"
    assert {l[-1].from_name for l in legs.values()} == {"AIIMS"}
    for mode in ("cab", "auto"):
        road = legs[f"mixed_{mode}"][-1]
        assert (road.traffic_min, road.traffic, road.distance_km) == (20, "live", 12.6)
    assert legs["mixed_bike_taxi"][-1].traffic is None, "two-wheelers are timed separately"


@pytest.mark.parametrize("times", [{}, {2.0: RoadTime(1, 12.0, "live")}])
def test_exit_choice_stays_rough_when_the_best_cannot_be_timed(yellow_line, times):
    run, _ = yellow_line
    legs = run(times, slow_road=0.8)
    assert {l[-1].from_name for l in legs.values()} == {"Saket"}
    assert all(l[-1].traffic is None for l in legs.values())


def _pick(times):
    """Saket alone on one road; Green Park (8 km), AIIMS (6 km) and INA (5.5 km) on another."""
    exits = [_exit("Saket", 60, 20), _exit("Green Park", 62, 28), _exit("AIIMS", 63, 32), _exit("INA", 66, 37)]
    exits = [e._replace(point=Point(lat=i, lng=1)) for i, e in enumerate(exits)]
    north = {(5, 6): 5.5}
    paths = [{(1, 2): 12.0}, {**north, (4, 5): 0.5, (3, 4): 2.0}, {**north, (4, 5): 0.5}, north]
    asked = []

    def exit_times(options):
        names = [exits[int(p.lat)].name for p, _, _ in options]
        asked.append(names)
        return [RoadTime(times[n], 9.9, "live") if times.get(n) else None for n in names]
    picked = transit._pick_with_traffic(exits, lambda points: paths, exit_times)
    return picked and (picked[0].name, picked[1].minutes), asked


def test_the_best_estimate_in_a_corridor_is_checked_once():
    # Green Park 28 + 40 = 68. At its speed AIIMS is about 32 + 30 = 62 and INA 37 + 27.5 = 64.5.
    assert _pick({"Saket": 70, "Green Park": 40, "AIIMS": 31, "INA": 1}) == (
        ("AIIMS", 31), [["Saket", "Green Park"], ["AIIMS"]])


def test_a_wrong_estimate_does_not_win():
    # AIIMS turns out at 32 + 45, slower than Green Park's 68.
    assert _pick({"Saket": 70, "Green Park": 40, "AIIMS": 45})[0] == ("Green Park", 40)
    assert _pick({"Saket": 70, "Green Park": 40})[0] == ("Green Park", 40), "the check failed"


def test_no_extra_request_for_a_small_gain():
    # Green Park 28 + 20 = 48; AIIMS about 32 + 15 = 47: not worth asking.
    assert _pick({"Saket": 70, "Green Park": 20, "AIIMS": 1}) == (("Green Park", 20), [["Saket", "Green Park"]])
