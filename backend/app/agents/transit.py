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
from typing import Any, Callable, Optional

import httpx

from app.config import settings
from app.core.schemas import Candidate, Leg, Mode, Point, Provenance, Range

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


def _leg(raw: dict[str, Any], mode: Mode) -> Leg:
    return Leg(mode=mode, distance_km=round(raw["distance"] / 1000, 2), time_min=Range(low=0, high=0),
               scheduled_min=round(raw["duration"] / 60, 1), line=_line_name(mode, raw["route"]),
               from_name=raw["from"]["name"], to_name=raw["to"]["name"])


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


def _mixed(itinerary: dict[str, Any], origin: Point, destination: Point, road_modes: list[Mode],
           road_km: RoadKm, road_min: Callable[[float, Mode], float]) -> list[tuple[float, list[Leg]]]:
    """Metro part of the way, then a road vehicle: for each road mode, the station along the
    itinerary's metro legs (intermediate stops included) that gives the shortest rough total of
    scheduled minutes so far plus road minutes from there. Rough times only pick the stop; the
    estimates agent prices and times the result like any other candidate."""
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
    first = raw_legs[0]
    long_access = OTP_MODE[first["mode"]] == Mode.walk and first["distance"] / 1000 > VEHICLE_ACCESS_MIN_KM
    board = Point(lat=first["to"]["lat"], lng=first["to"]["lon"])

    out = []
    for mode in road_modes:
        *kms, direct_km = road_km([s[2] for s in stops] + [origin], destination, mode)
        options = [(before[i] + t + road_min(km, mode), (i, name, pt, t, into), km)
                   for (i, name, pt, t, into), km in zip(stops, kms)
                   if MIN_EGRESS_KM <= km <= MAX_EGRESS_SHARE * direct_km]
        if not options:
            continue
        score, (i, name, _pt, t, into), km = min(options, key=lambda o: o[0])
        legs = [_leg(r, OTP_MODE[r["mode"]]) for r in raw_legs[:i]
                if not (OTP_MODE[r["mode"]] == Mode.walk and r["distance"] / 1000 < MIN_WALK_KM)]
        metro = _leg(raw_legs[i], Mode.metro).model_copy(update={
            "to_name": name, "scheduled_min": round(t, 1), "distance_km": round(into, 2)})
        legs += [metro, Leg(mode=mode, distance_km=round(km, 2), time_min=Range(low=0, high=0), from_name=name)]
        if long_access and legs[0].mode == Mode.walk:
            access_km = road_km([origin], board, mode)[0]
            score += road_min(access_km, mode) - first["duration"] / 60
            legs[0] = Leg(mode=mode, distance_km=round(access_km, 2), time_min=Range(low=0, high=0),
                          to_name=legs[0].to_name)
        out.append((score, legs))
    return out


def candidates(origin: Point, destination: Point, when: datetime, arrive_by: bool,
               allow_metro: bool, allow_bus: bool, road_modes: list[Mode],
               road_km: RoadKm, road_min: Callable[[float, Mode], float]) -> Optional[list[Candidate]]:
    """Up to three transit journeys, a bus-only journey when the first set has none, an auto-access
    variant of the best metro journey, and metro + road-vehicle journeys (one per allowed road
    mode). None when OTP is not configured or fails. road_km(points, to, mode) gives road
    distances from many points to one; road_min(km, mode) a rough road time for choosing stops."""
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
                                 time_min=Range(low=0, high=0), to_name=legs[0].to_name)
            if variant[-1].mode == Mode.walk and variant[-1].distance_km > AUTO_ACCESS_MIN_KM:
                variant[-1] = Leg(mode=Mode.auto, distance_km=round(road_km([alight], destination, Mode.auto)[0], 2),
                                  time_min=Range(low=0, high=0), from_name=legs[-1].from_name)
            if variant != legs:
                seen.add("auto")
                out.append(Candidate(id="transit_auto", label=_label(variant), legs=variant, provenance=[prov]))

    # Metro then a road vehicle: per road mode, the best exit over every journey that uses the metro.
    if road_modes:
        best: dict[Mode, tuple[float, list[Leg]]] = {}
        for it in found:
            if not has_metro(it) or not _legs(it):
                continue
            try:
                for score, legs in _mixed(it, origin, destination, road_modes, road_km, road_min):
                    mode = legs[-1].mode
                    if mode not in best or score < best[mode][0]:
                        best[mode] = (score, legs)
            except (KeyError, TypeError, ValueError):
                continue  # mixed journeys are extras: the plain transit ones still stand
        for mode in road_modes:
            if mode in best:
                legs = best[mode][1]
                out.append(Candidate(id=f"mixed_{mode.value}", label=_label(legs), legs=legs, provenance=[prov]))
    return out
