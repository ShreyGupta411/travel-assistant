"""Traffic times from TomTom, with fake responses only: when it runs, what it asks, how the answer
changes the estimates, and that every failure leaves the static estimate in place."""
import dataclasses
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.agents import estimates, traffic
from app.agents.context import build_context
from app.config import STATIC_NOTICE, TRAFFIC_NOTICE, Settings
from app.core.envelope import Envelope
from app.core.schemas import Candidate, Leg, Limits, Mode, Point, Range, TimeMode, TripRequest
from app.data import load_city
from app.planner.planner import plan

TZ = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=TZ)
CP, NOIDA = Point(lat=28.6315, lng=77.2167), Point(lat=28.5708, lng=77.3261)
AIIMS = Point(lat=28.5687, lng=77.2078)
ENV = Envelope(caller="app", users=["u-1"])
KEY = "fake-key"
Z = Range(low=0, high=0)


def req(**kw):
    return TripRequest(**{**dict(origin=CP, destination=NOIDA,
                                 limits=Limits(cost_max=900, time_max_min=200, comfort_min=0.1)), **kw})


def switch_on(monkeypatch, **kw):
    monkeypatch.setattr(traffic, "settings", dataclasses.replace(
        traffic.settings, **{"data_mode": "hybrid", "tomtom_api_key": KEY, **kw}))


@pytest.fixture
def tomtom(monkeypatch):
    """A fake TomTom: 40 min by car and 30 by motorcycle over 20 km, unless a test changes it."""
    fake = {"calls": [], "minutes": {"car": 40, "motorcycle": 30}, "reply": None}

    def get(url, params=None, timeout=None):
        fake["calls"].append((url, dict(params)))
        request = httpx.Request("GET", url)
        if fake["reply"] is not None:
            return fake["reply"](request)
        return httpx.Response(200, request=request, json={"routes": [{"summary": {
            "lengthInMeters": 20000, "travelTimeInSeconds": fake["minutes"][params["travelMode"]] * 60,
            "trafficDelayInSeconds": 300}}]})

    monkeypatch.setattr(traffic.httpx, "get", get)
    monkeypatch.setattr(traffic, "_pace", traffic._Pace(clock=lambda: 0.0, sleep=lambda s: None, limit=1000))
    switch_on(monkeypatch)
    return fake


def by_id(resp):
    return {o.candidate.id: o.candidate for o in resp.options + resp.closest_misses}


@pytest.mark.parametrize("off", [{"data_mode": "static"}, {"tomtom_api_key": ""}])
def test_no_request_without_both_the_mode_and_a_key(tomtom, monkeypatch, off):
    switch_on(monkeypatch, **off)
    r = plan(req(), ENV, now=NOW)
    assert tomtom["calls"] == []
    assert r.notice == STATIC_NOTICE and r.attribution is None


def test_road_times_come_from_traffic(tomtom):
    r = plan(req(), ENV, now=NOW)
    assert r.notice == TRAFFIC_NOTICE and "TomTom" in r.attribution
    timed = [c for c in by_id(r).values() if c.id.endswith("_direct") and c.legs[0].traffic]
    assert timed
    for c in timed:
        assert c.legs[0].traffic == "live" and c.legs[0].distance_km == 20
        assert any(p.source == "tomtom:live traffic" and p.confidence == "live" for p in c.provenance)
        assert c.estimated     # the fare is still an estimate


def test_cab_and_auto_share_one_request_and_now_sends_no_time(tomtom):
    plan(req(), ENV, now=NOW)
    modes = [p["travelMode"] for _, p in tomtom["calls"]]
    assert sorted(modes) == ["car", "motorcycle"]
    for url, p in tomtom["calls"]:
        assert "/28.6315,77.2167:28.5708,77.3261/json" in url
        assert "departAt" not in p and "arriveAt" not in p


def test_leg_time_uses_traffic_minutes():
    data, ctx = load_city("delhi"), build_context(req(), load_city("delhi"), NOW)
    cab = Leg(mode=Mode.cab, distance_km=20, time_min=Z, traffic_min=40)
    bike = Leg(mode=Mode.bike_taxi, distance_km=20, time_min=Z, traffic_min=40)
    t, b = estimates.leg_time(cab, ctx, data), estimates.leg_time(bike, ctx, data)
    assert (t.low, t.high) == pytest.approx((40 * 0.9 + 3, 40 * 1.1 + 10))
    assert (b.low, b.high) == pytest.approx((40 / 1.15 * 0.9 + 2, 40 * 1.1 + 6))   # may filter through queues


def test_slow_traffic_can_rule_a_route_out(tomtom):
    limits = Limits(cost_max=900, time_max_min=70, comfort_min=0.1)
    assert "cab_direct" in by_id(plan(req(limits=limits), ENV, now=NOW))
    tomtom["minutes"] = {"car": 120, "motorcycle": 120}
    r = plan(req(limits=limits), ENV, now=NOW)
    assert not any(o.candidate.id.endswith("_direct") for o in r.options)


@pytest.mark.parametrize("reply", [
    lambda rq: httpx.Response(403, request=rq, json={"error": "Forbidden"}),
    lambda rq: httpx.Response(429, request=rq),
    lambda rq: httpx.Response(200, request=rq, json={"routes": []}),
    lambda rq: httpx.Response(200, request=rq, text="not json"),
    lambda rq: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=rq)),
])
def test_failures_keep_the_static_answer(tomtom, monkeypatch, caplog, reply):
    tomtom["reply"] = reply
    with caplog.at_level(logging.DEBUG):
        failed = plan(req(), ENV, now=NOW)
    assert tomtom["calls"]
    assert KEY not in caplog.text
    switch_on(monkeypatch, data_mode="static")
    static = plan(req(), ENV, now=NOW)
    assert [o.model_dump() for o in failed.options] == [o.model_dump() for o in static.options]
    assert failed.notice == STATIC_NOTICE and failed.attribution is None


def test_later_departure_is_sent_and_marked_typical(tomtom):
    later = NOW + timedelta(hours=5)
    r = plan(req(time_mode=TimeMode.depart_at, time=later), ENV, now=NOW)
    assert {p["departAt"] for _, p in tomtom["calls"]} == {"2026-12-22T19:00:00+05:30"}
    assert {l.traffic for c in by_id(r).values() for l in c.legs if l.traffic} == {"typical"}


def test_arrive_by_asks_for_the_arrival_time(tomtom):
    r = plan(req(time_mode=TimeMode.arrive_by, time=NOW + timedelta(hours=5)), ENV, now=NOW)
    assert tomtom["calls"] and all(
        p["arriveAt"] == "2026-12-22T19:00:00+05:30" and "departAt" not in p for _, p in tomtom["calls"])
    for o in r.options:
        assert o.candidate.leave_by == NOW + timedelta(hours=5) - timedelta(minutes=o.candidate.time_min.high + 5)


def test_metro_then_bike_times_only_the_road_leg_after_the_metro(tomtom):
    data, r = load_city("delhi"), req()
    ctx = build_context(r, data, NOW)
    c = estimates.enrich(Candidate(id="mixed_bike_taxi", label="m", legs=[
        Leg(mode=Mode.metro, distance_km=20, time_min=Z, scheduled_min=38),
        Leg(mode=Mode.bike_taxi, distance_km=14, time_min=Z, start=AIIMS, end=NOIDA)]), ctx, data, 1)
    legs = traffic.refine([c], r, ctx, NOW)["mixed_bike_taxi"]
    assert legs[0].traffic is None and legs[1].traffic_min == 30
    (url, p), = tomtom["calls"]
    assert "28.5687,77.2078:" in url
    assert p["departAt"] == "2026-12-22T14:42:00+05:30"     # after 38 min of metro and its average wait


def test_only_the_best_few_are_asked_about(tomtom):
    data, r = load_city("delhi"), req()
    ctx = build_context(r, data, NOW)
    cands = [estimates.enrich(Candidate(id=f"c{i}", label="c", legs=[
        Leg(mode=Mode.cab, distance_km=5 + i, time_min=Z, start=Point(lat=28.5 + i / 100, lng=77.2), end=NOIDA)]),
        ctx, data, 1) for i in range(9)]
    assert set(traffic.refine(cands, r, ctx, NOW)) == {f"c{i}" for i in range(traffic.MAX_CANDIDATES)}
    assert len(tomtom["calls"]) == traffic.MAX_CANDIDATES


def test_exit_times_ask_by_car_for_when_the_station_is_reached(tomtom):
    r = req(time_mode=TimeMode.depart_at, time=NOW + timedelta(hours=1))
    ctx = build_context(r, load_city("delhi"), NOW)
    t, = traffic.exit_times([(AIIMS, 38, 40)], r, ctx, NOW)
    assert (t.minutes, t.km, t.kind) == (40, 20, "typical")
    (url, p), = tomtom["calls"]
    assert "28.5687,77.2078:" in url and p["travelMode"] == "car" and p["departAt"] == "2026-12-22T15:38:00+05:30"


def test_a_leg_already_timed_is_not_asked_again(tomtom):
    data, r = load_city("delhi"), req()
    ctx = build_context(r, data, NOW)
    c = estimates.enrich(Candidate(id="mixed_cab", label="m", legs=[
        Leg(mode=Mode.metro, distance_km=20, time_min=Z, scheduled_min=38),
        Leg(mode=Mode.cab, distance_km=14, time_min=Z, start=AIIMS, end=NOIDA, traffic_min=25, traffic="live")]),
        ctx, data, 1)
    assert traffic.refine([c], r, ctx, NOW) == {} and tomtom["calls"] == []


def test_nothing_is_kept_between_requests(tomtom):
    plan(req(), ENV, now=NOW)
    n = len(tomtom["calls"])
    plan(req(), ENV, now=NOW)
    assert len(tomtom["calls"]) == 2 * n       # TomTom's terms forbid storing results


def test_key_stays_private(tomtom):
    assert KEY not in repr(Settings(tomtom_api_key=KEY))
    assert KEY not in plan(req(), ENV, now=NOW).model_dump_json()


Q = traffic._Query((28.5, 77.2), (28.57, 77.32), "car")


def test_a_refused_request_is_retried_once(tomtom):
    answers = iter([429, 200, 429, 429])
    ok = {"routes": [{"summary": {"lengthInMeters": 20000, "travelTimeInSeconds": 2400}}]}
    tomtom["reply"] = lambda rq: httpx.Response(next(answers), request=rq, json=ok)
    assert traffic._fetch(Q) == (40, 20) and len(tomtom["calls"]) == 2
    assert traffic._fetch(Q) is None and len(tomtom["calls"]) == 4, "refused twice: static estimate"


def test_other_errors_are_not_retried(tomtom):
    tomtom["reply"] = lambda rq: httpx.Response(403, request=rq)
    assert traffic._fetch(Q) is None and len(tomtom["calls"]) == 1


def test_requests_are_spaced_to_the_limit():
    slept = []
    pace = traffic._Pace(limit=5, window=1.2, clock=lambda: 0.0, sleep=slept.append)
    assert [pace.wait_turn() for _ in range(12)] == [True] * 10 + [False] * 2, "2.4 s is too long to wait"
    assert slept == [1.2] * 5, "five at once, five in the next window"
