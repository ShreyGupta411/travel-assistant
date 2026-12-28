"""Traffic agent: travel times with traffic, for choosing where a metro + road journey leaves the
metro (stage 1) and for the road legs of the best candidates (stage 4).

Uses the TomTom Routing API. It runs only when DATA_MODE is hybrid (or live) AND TOMTOM_API_KEY is
set; otherwise no request is made and the static estimates stand. Any failure (timeout, blocked
key, free allowance used up) leaves that leg on its static estimate.

TomTom's terms forbid storing results (clause 11.4) or building data from them (11.6). Results are
used for the answer being built and dropped: do not cache, log or save them.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Callable, NamedTuple, Optional

import httpx

from app.agents.context import TZ, TripContext
from app.config import settings
from app.core.schemas import Candidate, Leg, Limits, Mode, Point, Provenance, Range, RoadTime, TimeMode, TripRequest
from app.planner import ranking

log = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)   # httpx logs full URLs at INFO, key included

TIMEOUT_S = 2.0
MAX_PER_WINDOW = 5            # TomTom's default limit is 5 routing requests per second per key
WINDOW_S = 1.2                # a little over a second, as requests do not arrive evenly spaced
MAX_WAIT_S = 2.0              # a leg that would wait longer than this keeps its static estimate
RETRY_AFTER_S = 1.0
MAX_CANDIDATES = 5            # only the best few are refined, to spare the monthly allowance
LIVE_WINDOW = timedelta(minutes=30)   # departures later than this rest on typical, not live, traffic
NOW_MARGIN = timedelta(minutes=2)     # closer than this is sent as "now": TomTom refuses past times
ATTRIBUTION = "Traffic: © TomTom"

# Autos share the car time; TomTom has no three-wheeler. Motorcycle routing is in beta.
TRAVEL_MODE = {Mode.cab: "car", Mode.auto: "car", Mode.bike_taxi: "motorcycle"}


class _Query(NamedTuple):
    start: tuple[float, float]
    end: tuple[float, float]
    travel_mode: str
    depart_at: Optional[str] = None      # neither set = leave now
    arrive_at: Optional[str] = None


class _Result(NamedTuple):
    minutes: float
    km: float


class _Pace:
    """Lets at most `limit` requests start in any `window` seconds, over all searches in this process."""

    def __init__(self, limit: int = MAX_PER_WINDOW, window: float = WINDOW_S,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.window, self.clock, self.sleep = window, clock, sleep
        self._starts: deque[float] = deque(maxlen=limit)
        self._lock = threading.Lock()

    def wait_turn(self) -> bool:
        """Wait for the next free start. False, without waiting, when that is too far off."""
        with self._lock:
            now = self.clock()
            full = len(self._starts) == self._starts.maxlen
            start = max(now, self._starts[0] + self.window) if full else now
            if start - now > MAX_WAIT_S:
                return False
            self._starts.append(start)
        if start > now:
            self.sleep(start - now)
        return True


_pace = _Pace()


def enabled() -> bool:
    return settings.data_mode in ("hybrid", "live") and bool(settings.tomtom_api_key)


def _fetch(q: _Query) -> Optional[_Result]:
    params = {"key": settings.tomtom_api_key, "travelMode": q.travel_mode, "traffic": "true",
              "routeType": "fastest", "routeRepresentation": "summaryOnly"}
    if q.depart_at:
        params["departAt"] = q.depart_at
    if q.arrive_at:
        params["arriveAt"] = q.arrive_at
    points = f"{q.start[0]},{q.start[1]}:{q.end[0]},{q.end[1]}"
    try:
        for last_try in (False, True):
            if not _pace.wait_turn():
                log.warning("Too many TomTom requests waiting; using the static estimate")
                return None
            r = httpx.get(f"{settings.tomtom_url}/routing/1/calculateRoute/{points}/json",
                          params=params, timeout=TIMEOUT_S)
            if r.status_code != 429 or last_try:
                break
            _pace.sleep(RETRY_AFTER_S)       # refused for sending too many at once: ask once more
        if r.status_code != 200:
            log.warning("TomTom answered %s; using the static estimate", r.status_code)
            return None
        s = r.json()["routes"][0]["summary"]
        minutes, km = s["travelTimeInSeconds"] / 60, s["lengthInMeters"] / 1000
        return _Result(minutes, km) if minutes > 0 and km > 0 else None
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as e:
        log.warning("TomTom failed (%s); using the static estimate", type(e).__name__)   # no URL: it holds the key
        return None


def _to_time(leg: Leg) -> bool:
    return leg.mode in TRAVEL_MODE and leg.start is not None and leg.end is not None and leg.traffic is None


def _ask(queries: list[_Query]) -> dict[_Query, Optional[_Result]]:
    unique = list(dict.fromkeys(queries))         # cab and auto over the same road ask once
    if not unique:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(unique))) as pool:
        return dict(zip(unique, pool.map(_fetch, unique)))


def exit_times(options: list[tuple[Point, float, float]], req: TripRequest, ctx: TripContext,
               now: datetime | None = None) -> list[Optional[RoadTime]]:
    """Car times to the destination from a few stations. Each option is the station, the minutes until
    the traveller gets there, and the rough road minutes from there."""
    now = (now or datetime.now(TZ)).astimezone(TZ)
    asked = [_query(Leg(mode=Mode.cab, distance_km=0, time_min=Range(low=rough, high=rough),
                        start=station, end=req.destination), True, ride, req, ctx, now)
             for station, ride, rough in options]
    results = _ask([q for q, _ in asked])
    return [RoadTime(r.minutes, r.km, kind) if (r := results[q]) else None for q, kind in asked]


def _query(leg: Leg, is_last: bool, offset_min: float, req: TripRequest, ctx: TripContext,
           now: datetime) -> Optional[tuple[_Query, str]]:
    """The request for one road leg, and whether its answer rests on live or typical traffic."""
    if not _to_time(leg):
        return None
    base = _Query((leg.start.lat, leg.start.lng), (leg.end.lat, leg.end.lng), TRAVEL_MODE[leg.mode])
    if is_last and req.time_mode == TimeMode.arrive_by and req.time is not None:
        arrive = (req.time if req.time.tzinfo else req.time.replace(tzinfo=TZ)).astimezone(TZ)
        departs = arrive - timedelta(minutes=leg.time_min.mid)
        if departs <= now + NOW_MARGIN:
            return base, "live"
        return base._replace(arrive_at=arrive.isoformat(timespec="seconds")), _kind(departs, now)
    departs = ctx.when + timedelta(minutes=offset_min)
    if departs <= now + NOW_MARGIN:
        return base, "live"
    return base._replace(depart_at=departs.isoformat(timespec="seconds")), _kind(departs, now)


def _kind(departs: datetime, now: datetime) -> str:
    return "live" if departs - now <= LIVE_WINDOW else "typical"


def shortlist(cands: list[Candidate], limits: Limits) -> list[Candidate]:
    """The best few candidates that still have a road leg for TomTom to time."""
    timed = [c for c in cands if any(_to_time(l) for l in c.legs)]
    return sorted(timed, key=lambda c: ranking.sort_key(c, limits))[:MAX_CANDIDATES]


def refine(cands: list[Candidate], req: TripRequest, ctx: TripContext,
           now: datetime | None = None) -> dict[str, list[Leg]]:
    """Legs with traffic times, by candidate id, for candidates where at least one leg was timed.
    The caller works out ranges, fares and comfort again from these legs."""
    if not enabled():
        return {}
    now = (now or datetime.now(TZ)).astimezone(TZ)
    wanted: dict[tuple[str, int], tuple[_Query, str]] = {}
    chosen = shortlist(cands, req.limits)
    for c in chosen:
        offset = 0.0
        for i, leg in enumerate(c.legs):
            q = _query(leg, i == len(c.legs) - 1, offset, req, ctx, now)
            if q:
                wanted[(c.id, i)] = q
            offset += leg.time_min.mid
    results = _ask([q for q, _ in wanted.values()])

    out: dict[str, list[Leg]] = {}
    for c in chosen:
        legs = list(c.legs)
        for i, leg in enumerate(legs):
            q, kind = wanted.get((c.id, i), (None, None))
            res = results.get(q)
            if res:
                # Distance too, so that the time and the fare describe the same road.
                legs[i] = leg.model_copy(update={
                    "traffic_min": round(res.minutes, 1), "traffic": kind, "distance_km": round(res.km, 2)})
        if legs != c.legs:
            out[c.id] = legs
    return out


def provenance(legs: list[Leg], now: datetime | None = None) -> Provenance:
    live = any(l.traffic == "live" for l in legs)
    return Provenance(source="tomtom:live traffic" if live else "tomtom:typical traffic",
                      confidence="live" if live else "inferred",
                      as_of=(now or datetime.now(TZ)).astimezone(TZ).isoformat(timespec="minutes"))
