import itertools
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.config import STATIC_NOTICE
from app.core.envelope import Envelope
from app.core.schemas import Baseline, Candidate, Limits, Mode, Point, Range, TripRequest, WeatherInput
from app.main import app
from app.planner import ranking
from app.planner.planner import plan
from app.registry.registry import RegistryError

TZ = ZoneInfo("Asia/Kolkata")
CP = Point(lat=28.6315, lng=77.2167)        # Connaught Place
NOIDA = Point(lat=28.5708, lng=77.3261)      # Noida Sector 18
OFFPEAK = datetime(2026, 12, 18, 14, 0, tzinfo=TZ)
ENV = Envelope(caller="app", users=["u-1"])


def req(**kw):
    base = dict(origin=CP, destination=NOIDA,
                limits=Limits(cost_max=500, time_max_min=90, comfort_min=0.3))
    base.update(kw)
    return TripRequest(**base)


def test_returns_options_with_static_notice():
    r = plan(req(), ENV, now=OFFPEAK)
    assert r.options, "expected at least one option"
    assert r.notice == STATIC_NOTICE
    assert len(r.options) <= 4


def test_rain_vetoes_bike_taxi():
    r = plan(req(weather=WeatherInput(raining=True)), ENV, now=OFFPEAK)
    assert Mode.bike_taxi in r.vetoed_modes
    modes = {l.mode for o in r.options for l in o.candidate.legs}
    assert Mode.bike_taxi not in modes


def test_metro_unavailable_late_night():
    late = datetime(2026, 12, 18, 23, 30, tzinfo=TZ)
    r = plan(req(), ENV, now=late)
    modes = {l.mode for o in r.options for l in o.candidate.legs}
    assert Mode.metro not in modes


def test_impossible_limits_return_closest_miss():
    r = plan(req(limits=Limits(cost_max=500, time_max_min=5, comfort_min=0.3)), ENV, now=OFFPEAK)
    assert r.options == []
    assert r.closest_misses
    assert r.failed_limit and "min" in r.failed_limit


def test_options_beat_baseline_and_exclude_it():
    b = Baseline(mode=Mode.cab, cost=400, time_min=45, comfort=0.9)
    r = plan(req(baseline=b), ENV, now=OFFPEAK)
    for o in r.options:
        c = o.candidate
        assert not (len(c.legs) == 1 and c.legs[0].mode == Mode.cab)
        assert c.cost_per_person.mid < b.cost or c.time_min.mid < b.time_min or c.comfort > b.comfort


def test_group_shares_cab_cost():
    solo = plan(req(), ENV, now=OFFPEAK)
    group = plan(req(group_size=4), ENV, now=OFFPEAK)
    cab = lambda r: next((o.candidate for o in r.options + r.closest_misses if o.candidate.id == "cab_direct"), None)  # noqa: E731
    if cab(solo) and cab(group):
        assert cab(group).cost_per_person.mid < cab(solo).cost_per_person.mid


def test_unknown_caller_is_refused():
    with pytest.raises(RegistryError):
        plan(req(), Envelope(caller="third-party", users=["u-1"]), now=OFFPEAK)


def test_overlapping_ranges_do_not_dominate():
    a = Candidate(id="a", label="a", legs=[], time_min=Range(low=30, high=40),
                  cost_per_person=Range(low=50, high=60), comfort=0.7)
    b = Candidate(id="b", label="b", legs=[], time_min=Range(low=35, high=45),
                  cost_per_person=Range(low=55, high=65), comfort=0.7)
    assert not ranking.dominates(a, b)
    c = b.model_copy(update={"cost_per_person": Range(low=100, high=120)})
    assert ranking.dominates(a, c)


def test_tradeoff_numbers_come_from_candidate():
    c = Candidate(id="x", label="x", legs=[], time_min=Range(low=40, high=50),
                  cost_per_person=Range(low=50, high=70), comfort=0.8)
    b = Baseline(mode=Mode.cab, cost=400, time_min=45, comfort=0.9)
    assert ranking.tradeoff(c, b) == "₹340 cheaper, similar time, less comfortable"


def test_api_endpoint():
    client = TestClient(app)
    assert client.get("/health").json()["status"] == "ok"
    body = req().model_dump(mode="json")
    resp = client.post("/v1/plan", json=body, headers={"X-User-Id": "u-1"})
    assert resp.status_code == 200
    assert "options" in resp.json()


def _option(id, time, cost, comfort):
    return Candidate(id=id, label=id, legs=[], time_min=Range(low=time[0], high=time[1]),
                     cost_per_person=Range(low=cost[0], high=cost[1]), comfort=comfort)


def test_a_beaten_option_does_not_remove_others():
    # DLF Galleria -> Noida Sector 18: metro beats metro + auto, which beats metro + bike, but metro
    # does not beat metro + bike, which is clearly faster.
    metro = _option("metro", (99, 130), (64, 64), 0.68)
    metro_auto = _option("metro_auto", (86, 121), (91, 97), 0.69)
    metro_bike = _option("metro_bike", (76, 106), (179, 240), 0.61)
    assert ranking.dominates(metro, metro_auto) and ranking.dominates(metro_auto, metro_bike)
    assert not ranking.dominates(metro, metro_bike)
    for order in itertools.permutations([metro, metro_auto, metro_bike]):
        assert {c.id for c in ranking.pareto(list(order))} == {"metro", "metro_bike"}


def test_options_beating_each_other_in_a_circle_are_all_kept(monkeypatch):
    a, b, c = (_option(i, (10, 20), (10, 20), 0.5) for i in "abc")
    beats = {("a", "b"), ("b", "c"), ("c", "a")}
    monkeypatch.setattr(ranking, "dominates", lambda x, y: (x.id, y.id) in beats)
    assert [x.id for x in ranking.pareto([a, b, c])] == ["a", "b", "c"]
