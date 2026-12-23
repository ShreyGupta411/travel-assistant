"""Transit candidates from a self-hosted OpenTripPlanner (stage 1, called by the route agent).

OTP plans walk + metro + bus journeys on the GTFS timetables (DMRC metro, DTC and DIMTS buses).
On top of those, this module builds mixed journeys OTP cannot price: metro for part of the way,
then a bike taxi, auto or cab from a station along the line (and the same vehicle to the first
station when the walk there is long). OTP returns scheduled times and distances only: fares,
comfort and the time ranges shown to the user are still worked out by the estimates agent. Any
OTP failure returns None, and the route agent falls back to its heuristic metro and bus legs.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Callable, NamedTuple, Optional

import httpx

from app.config import settings
from app.core.schemas import Candidate, Leg, Mode, Point, Provenance, Range, RoadTime

TIMEOUT_S = 2.5
MIN_WALK_KM = 0.05            # drop walk legs shorter than this (stepping off at a stop)
AUTO_ACCESS_MIN_KM = 1.0      # first or last walk longer than this gets an auto variant
TRANSFER_PENALTY_S = 600      # OTP cost per change, so it prefers fewer changes over a few minutes saved
MAX_VEHICLE_LEGS = 3          # journeys with more boardings than this are not offered
MIN_EGRESS_KM = 3.0           # getting off for a road vehicle only makes sense this far from the end;
                              # shorter last miles are the auto variant's job
MAX_EGRESS_SHARE = 0.7        # the road leg must be at most this share of the direct road trip,
                              # or the metro part is not saving any road distance
VEHICLE_ACCESS_MIN_KM = 2.0   # in a metro + road journey, a walk to the first station longer than this
                              # is replaced by the same road vehicle
SAME_CORRIDOR = 0.6           # stations whose road routes share at least this much are one corridor
MAX_CORRIDORS = 3             # corridors compared with traffic times: one request each
CORRIDOR_MARGIN_MIN = 15      # corridors roughly this much slower than the best are not worth a request
CHECK_GAIN_MIN = 2            # another station must look this much quicker to be worth one more request
ROAD_NAMES = {Mode.auto: "Auto", Mode.bike_taxi: "Bike taxi", Mode.cab: "Cab"}

OTP_MODE = {"SUBWAY": Mode.metro, "RAIL": Mode.metro, "TRAM": Mode.metro, "BUS": Mode.bus, "WALK": Mode.walk}

QUERY = """query($from: InputCoordinates!, $to: InputCoordinates!, $date: String!, $time: String!,
  $arriveBy: Boolean!, $modes: [TransportMode], $n: Int!, $transferPenalty: Int!) {
  plan(from: $from, to: $to, date: $date, time: $time, arriveBy: $arriveBy,
       transportModes: $modes, numItineraries: $n, transferPenalty: $transferPenalty) {
    itineraries {
      duration
      legs { mode distance duration startTime
             from { name lat lon } to { name lat lon }
             route { shortName longName }
             intermediatePlaces { name lat lon arrivalTime } }
    }
  }
}"""


def _line_name(mode: Mode, route: dict[str, Any] | None) -> Optional[str]:
    if not route:
        return None
    if mode == Mode.metro:
        # DMRC long names look like "BLUE_Dwarka Sector - 21 to Noida Electronic City".
        colour = (route.get("longName") or "").split("_")[0].strip()
        return f"{colour.title()} line" if colour else route.get("shortName")
    short = route.get("shortName") or ""
    return re.sub(r"\s*(UP|DOWN)$", "", short) or None   # DTC "548UP" -> "548"


def _plan(req_from: Point, req_to: Point, when: datetime, arrive_by: bool,
          modes: list[str], n: int) -> list[dict[str, Any]]:
    variables = {
        "from": {"lat": req_from.lat, "lon": req_from.lng},
        "to": {"lat": req_to.lat, "lon": req_to.lng},
        "date": when.strftime("%Y-%m-%d"), "time": when.strftime("%H:%M"),
        "arriveBy": arrive_by, "modes": [{"mode": m} for m in modes], "n": n,
        "transferPenalty": TRANSFER_PENALTY_S,
    }
    r = httpx.post(f"{settings.otp_url}/otp/gtfs/v1", json={"query": QUERY, "variables": variables},
                   timeout=TIMEOUT_S)
    r.raise_for_status()
    body = r.json()
    if body.get("errors"):
        raise ValueError(body["errors"])
    return body["data"]["plan"]["itineraries"]


def _stop_name(name: str) -> Optional[str]:
    """OTP calls the ends of the trip "Origin" and "Destination"; the app knows their real names."""
    return None if name in ("Origin", "Destination") else name


def _leg(raw: dict[str, Any], mode: Mode) -> Leg:
    return Leg(mode=mode, distance_km=round(raw["distance"] / 1000, 2), time_min=Range(low=0, high=0),
               scheduled_min=round(raw["duration"] / 60, 1), line=_line_name(mode, raw["route"]),
               from_name=_stop_name(raw["from"]["name"]), to_name=_stop_name(raw["to"]["name"]),
               start=Point(lat=raw["from"]["lat"], lng=raw["from"]["lon"]),
               end=Point(lat=raw["to"]["lat"], lng=raw["to"]["lon"]))


def _legs(itinerary: dict[str, Any]) -> tuple[list[Leg], Point, Point] | None:
    """OTP legs to our legs, plus the first boarding and last alighting stop. None if any leg
    uses a mode we do not model, or if there is no transit leg at all."""
    legs: list[Leg] = []
    for raw in itinerary["legs"]:
        mode = OTP_MODE.get(raw["mode"])
        if mode is None:
            return None
        if mode == Mode.walk and raw["distance"] / 1000 < MIN_WALK_KM:
            continue
        legs.append(_leg(raw, mode))
    transit = [raw for raw in itinerary["legs"] if OTP_MODE.get(raw["mode"]) in (Mode.metro, Mode.bus)]
    if not transit or len(transit) > MAX_VEHICLE_LEGS:
        return None
    board = Point(lat=transit[0]["from"]["lat"], lng=transit[0]["from"]["lon"])
    alight = Point(lat=transit[-1]["to"]["lat"], lng=transit[-1]["to"]["lon"])
    return legs, board, alight


def _label(legs: list[Leg]) -> str:
    parts = []
    for leg in legs:
        name = {Mode.walk: "Walk", Mode.metro: "Metro", Mode.bus: "Bus", **ROAD_NAMES}[leg.mode]
        if leg.line:
            name += f" ({leg.line})"
        if not parts or parts[-1] != name:
            parts.append(name)
    return " + ".join(parts)


def _signature(legs: list[Leg]) -> str:
    return "|".join(f"{l.mode.value}:{l.line or ''}" for l in legs if l.mode != Mode.walk)


RoadKm = Callable[[list[Point], Point, Mode], list[float]]


RoadMin = Callable[[float, Mode], float]
RoadPath = dict[tuple[int, int], float]      # road segments (map node pairs) to their length
# (station, minutes until there, rough road minutes from there) for each option -> road times by car.
ExitTimes = Callable[[list[tuple[Point, float, float]]], list[Optional[RoadTime]]]


class _Exit(NamedTuple):
    """Leaving the metro at one station, for one road mode. Rough times only choose the station; the
    estimates agent prices and times the result like any other candidate."""
    score: float          # rough minutes for the whole trip
    ride_min: float       # scheduled minutes until the station
    itinerary: int
    leg: int
    name: str
    point: Point
    into_min: float       # minutes and km into the metro leg where the station lies
    into_km: float
    road_km: float
    access_km: Optional[float]     # road vehicle to the first station, when the walk there is long

    @property
    def key(self) -> tuple[int, int, str]:
        return self.itinerary, self.leg, self.name


def _exits(index: int, itinerary: dict[str, Any], origin: Point, destination: Point, mode: Mode,
           road_km: RoadKm, road_min: RoadMin) -> list[_Exit]:
    """Every station along the itinerary's metro legs (intermediate stops included) where changing
    to the road mode makes sense."""
    raw_legs = itinerary["legs"]
    if any(OTP_MODE.get(r["mode"]) is None for r in raw_legs):
        return []
    stops: list[tuple[int, str, Point, float, float]] = []   # leg index, name, point, minutes, km into leg
    for i, r in enumerate(raw_legs):
        if OTP_MODE[r["mode"]] != Mode.metro:
            continue
        dur_min = max(r["duration"] / 60, 0.1)
        for p in r.get("intermediatePlaces") or []:
            t = (p["arrivalTime"] - r["startTime"]) / 60000
            stops.append((i, p["name"], Point(lat=p["lat"], lng=p["lon"]), t, r["distance"] / 1000 * t / dur_min))
        stops.append((i, r["to"]["name"], Point(lat=r["to"]["lat"], lng=r["to"]["lon"]), dur_min, r["distance"] / 1000))
    if not stops:
        return []
    before = [sum(r["duration"] for r in raw_legs[:i]) / 60 for i in range(len(raw_legs))]
    *kms, direct_km = road_km([s[2] for s in stops] + [origin], destination, mode)

    first, access_km, access_extra = raw_legs[0], None, 0.0
    if OTP_MODE[first["mode"]] == Mode.walk and first["distance"] / 1000 > VEHICLE_ACCESS_MIN_KM:
        access_km = road_km([origin], Point(lat=first["to"]["lat"], lng=first["to"]["lon"]), mode)[0]
        access_extra = road_min(access_km, mode) - first["duration"] / 60
    return [_Exit(before[i] + t + access_extra + road_min(km, mode), before[i] + t + access_extra,
                  index, i, name, pt, t, into, km, access_km)
            for (i, name, pt, t, into), km in zip(stops, kms)
            if MIN_EGRESS_KM <= km <= MAX_EGRESS_SHARE * direct_km]


def _mixed_legs(itinerary: dict[str, Any], e: _Exit, origin: Point, destination: Point, mode: Mode) -> list[Leg]:
    raw_legs = itinerary["legs"]
    legs = [_leg(r, OTP_MODE[r["mode"]]) for r in raw_legs[:e.leg]
            if not (OTP_MODE[r["mode"]] == Mode.walk and r["distance"] / 1000 < MIN_WALK_KM)]
    legs.append(_leg(raw_legs[e.leg], Mode.metro).model_copy(update={
        "to_name": e.name, "end": e.point, "scheduled_min": round(e.into_min, 1), "distance_km": round(e.into_km, 2)}))
    legs.append(Leg(mode=mode, distance_km=round(e.road_km, 2), time_min=Range(low=0, high=0),
                    from_name=e.name, start=e.point, end=destination))
    if e.access_km is not None:
        board = raw_legs[0]["to"]
        legs[0] = Leg(mode=mode, distance_km=round(e.access_km, 2), time_min=Range(low=0, high=0),
                      to_name=legs[0].to_name, start=origin, end=Point(lat=board["lat"], lng=board["lon"]))
    return legs


def _shared(a: RoadPath, b: RoadPath) -> float:
    """Share of the longer route that both routes run along."""
    longer = max(sum(a.values()), sum(b.values()))
    return sum(d for seg, d in a.items() if seg in b) / longer if longer else 0.0


def corridors(exits: list[_Exit], paths: list[Optional[RoadPath]]) -> list[list[tuple[_Exit, RoadPath]]]:
    """Stations grouped by road corridor, best rough time first in and across groups. Stations whose
    routes to the destination are mostly the same road meet the same traffic, so timing the first of
    a group tells the speed for the rest."""
    groups: list[list[tuple[_Exit, RoadPath]]] = []
    for e, path in sorted(((e, p) for e, p in zip(exits, paths) if p), key=lambda x: x[0].score):
        closest = max(groups, key=lambda g: _shared(path, g[0][1]), default=None)
        if closest and _shared(path, closest[0][1]) >= SAME_CORRIDOR:
            closest.append((e, path))
        else:
            groups.append([(e, path)])
    return [g for g in groups if g[0][0].score <= groups[0][0][0].score + CORRIDOR_MARGIN_MIN][:MAX_CORRIDORS]


def _pick_with_traffic(exits: list[_Exit], road_paths: Callable[[list[Point]], list[Optional[RoadPath]]],
                       exit_times: ExitTimes) -> Optional[tuple[_Exit, RoadTime]]:
    """The quickest station by traffic times, in two rounds: time one station per corridor, estimate
    the others at their corridor's speed for free, then time only the best estimate if it looks
    clearly quicker. A station is only ever chosen on a real time, never on an estimate.
    None (keep the rough choice) when there is nothing to compare, or when the roughly best station
    could not be timed."""
    nearest: dict[str, _Exit] = {}          # a station on several itineraries counts once
    for e in exits:
        if e.name not in nearest or e.score < nearest[e.name].score:
            nearest[e.name] = e
    stations = list(nearest.values())
    if len(stations) < 2:
        return None
    groups = corridors(stations, road_paths([e.point for e in stations]))
    if not groups:
        return None

    def ask(options: list[_Exit]) -> list[Optional[RoadTime]]:
        return exit_times([(e.point, e.ride_min, e.score - e.ride_min) for e in options])

    def total(choice: tuple[_Exit, RoadTime]) -> float:
        return choice[0].ride_min + choice[1].minutes

    times = ask([g[0][0] for g in groups])
    if times[0] is None:
        return None
    best = min(((g[0][0], t) for g, t in zip(groups, times) if t), key=total)
    estimates = [(e.ride_min + t.minutes * sum(path.values()) / sum(g[0][1].values()), e)
                 for g, t in zip(groups, times) if t for e, path in g[1:]]
    if estimates:
        estimated, e = min(estimates, key=lambda x: x[0])
        if estimated <= total(best) - CHECK_GAIN_MIN and (t := ask([e])[0]):
            best = min(best, (e, t), key=total)
    return best


def candidates(origin: Point, destination: Point, when: datetime, arrive_by: bool,
               allow_metro: bool, allow_bus: bool, road_modes: list[Mode],
               road_km: RoadKm, road_min: RoadMin,
               road_paths: Optional[Callable[[list[Point]], list[Optional[RoadPath]]]] = None,
               exit_times: Optional[ExitTimes] = None) -> Optional[list[Candidate]]:
    """Up to three transit journeys, a bus-only journey when the first set has none, an auto-access
    variant of the best metro journey, and metro + road-vehicle journeys (one per allowed road
    mode). None when OTP is not configured or fails. road_km(points, to, mode) gives road
    distances from many points to one; road_min(km, mode) a rough road time for choosing stops.
    With road_paths (routes from stations to the destination) and exit_times (traffic times from a
    few of them), the station where a mixed journey leaves the metro is chosen with traffic."""
    allow_auto = Mode.auto in road_modes
    if not settings.otp_url or not (allow_metro or allow_bus):
        return None
    transit_modes = (["SUBWAY", "RAIL"] if allow_metro else []) + (["BUS"] if allow_bus else [])
    prov = Provenance(source="otp:gtfs DMRC+DTC", confidence="cached",
                      as_of=settings.transit_data_as_of or None)
    try:
        found = _plan(origin, destination, when, arrive_by, ["WALK", *transit_modes], 3)
        has_metro = lambda it: any(OTP_MODE.get(r["mode"]) == Mode.metro for r in it["legs"])  # noqa: E731
        if allow_metro and not any(has_metro(it) for it in found):
            found += _plan(origin, destination, when, arrive_by, ["WALK", "SUBWAY", "RAIL"], 1)
        parsed = [p for p in (_legs(it) for it in found) if p]
        if allow_bus and not any(all(l.mode != Mode.metro for l in p[0]) for p in parsed):
            parsed += [p for p in (_legs(it) for it in _plan(
                origin, destination, when, arrive_by, ["WALK", "BUS"], 3)) if p][:1]
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return None

    out: list[Candidate] = []
    seen: set[str] = set()
    for legs, board, alight in parsed:
        sig = _signature(legs)
        if sig in seen:
            continue
        seen.add(sig)
        n_journeys = sum(1 for c in out if c.id != "transit_auto") + 1
        out.append(Candidate(id=f"transit_{n_journeys}", label=_label(legs), legs=legs, provenance=[prov]))

        uses_metro = any(l.mode == Mode.metro for l in legs)
        if allow_auto and uses_metro and "auto" not in seen:
            variant = list(legs)
            if variant[0].mode == Mode.walk and variant[0].distance_km > AUTO_ACCESS_MIN_KM:
                variant[0] = Leg(mode=Mode.auto, distance_km=round(road_km([origin], board, Mode.auto)[0], 2),
                                 time_min=Range(low=0, high=0), to_name=legs[0].to_name,
                                 start=origin, end=board)
            if variant[-1].mode == Mode.walk and variant[-1].distance_km > AUTO_ACCESS_MIN_KM:
                variant[-1] = Leg(mode=Mode.auto, distance_km=round(road_km([alight], destination, Mode.auto)[0], 2),
                                  time_min=Range(low=0, high=0), from_name=legs[-1].from_name,
                                  start=alight, end=destination)
            if variant != legs:
                seen.add("auto")
                out.append(Candidate(id="transit_auto", label=_label(variant), legs=variant, provenance=[prov]))

    # Metro then a road vehicle, one journey per road mode. The station is the best by rough time over
    # every metro journey; with traffic times available, the best by those (see _pick_with_traffic).
    exits: dict[Mode, list[_Exit]] = {}
    for mode in road_modes:
        exits[mode] = []
        for n, it in enumerate(found):
            if not has_metro(it) or not _legs(it):
                continue
            try:
                exits[mode] += _exits(n, it, origin, destination, mode, road_km, road_min)
            except (KeyError, TypeError, ValueError):
                continue  # mixed journeys are extras: the plain transit ones still stand
    # Corridors are compared by car: a two-wheeler uses the same roads, and one set of requests serves all.
    compare = next((m for m in (Mode.cab, Mode.auto, Mode.bike_taxi) if exits.get(m)), None)
    picked = None
    if compare and road_paths and exit_times:
        picked = _pick_with_traffic(exits[compare], road_paths, exit_times)
    for mode in road_modes:
        if not exits[mode]:
            continue
        e = min(exits[mode], key=lambda x: x.score)
        same = next((x for x in exits[mode] if picked and x.key == picked[0].key), None)
        legs = _mixed_legs(found[(same or e).itinerary], same or e, origin, destination, mode)
        if same and mode in (Mode.cab, Mode.auto):
            t = picked[1]           # already timed by car; the traffic agent need not ask again
            legs[-1] = legs[-1].model_copy(update={
                "traffic_min": round(t.minutes, 1), "traffic": t.kind, "distance_km": round(t.km, 2)})
        out.append(Candidate(id=f"mixed_{mode.value}", label=_label(legs), legs=legs, provenance=[prov]))
    return out
