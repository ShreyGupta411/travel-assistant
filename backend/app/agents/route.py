"""Route agent: builds candidate routes as lists of legs (stage 1).

Uses self-hosted OSRM for road distances when configured; otherwise straight-line distance
times a detour factor. Metro and bus journeys come from OpenTripPlanner when configured; if it
is unset, down or finds nothing, they fall back to a heuristic shape marked heuristic.
"""
from __future__ import annotations

import math
from typing import Any

import httpx

from app.agents import transit
from app.agents.context import TZ, TripContext
from app.config import settings
from app.core.schemas import Candidate, Leg, Mode, Point, Provenance, Range, TimeMode, TripRequest

ZERO = Range(low=0, high=0)


def haversine_km(a: Point, b: Point) -> float:
    r = 6371.0
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lng - a.lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


# Which OSRM profile measures each road mode. Two-wheeler uses the car graph until a tuned
# twowheeler.lua exists; the time estimate applies a two-wheeler speed factor on top.
PROFILE_FOR_MODE = {Mode.cab: "car", Mode.auto: "car", Mode.bike_taxi: "twowheeler", Mode.walk: "foot"}


def _osrm_url(profile: str) -> str:
    return {"car": settings.osrm_car_url, "foot": settings.osrm_foot_url,
            "twowheeler": settings.osrm_twowheeler_url}[profile]


def road_distance_km(a: Point, b: Point, data: dict[str, Any], osrm_url: str = "",
                     profile: str = "car") -> tuple[float, Provenance]:
    """Network distance from OSRM for one profile; straight-line x detour factor if OSRM is unset
    or does not answer within the timeout."""
    url = osrm_url or _osrm_url(profile)
    if url:
        try:
            # osrm-routed ignores the profile name in the path: each profile is its own server.
            r = httpx.get(f"{url}/route/v1/{profile}/{a.lng},{a.lat};{b.lng},{b.lat}",
                          params={"overview": "false"}, timeout=1.5)
            r.raise_for_status()
            return r.json()["routes"][0]["distance"] / 1000, Provenance(
                source=f"osrm:{profile}", confidence="cached", as_of=settings.routing_data_as_of or None)
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            pass  # fall back to the estimate below
    km = haversine_km(a, b) * data["road_detour_factor"]
    return km, Provenance(source="straight-line x detour factor", confidence="inferred")


def _leg(mode: Mode, km: float, heuristic: bool = False) -> Leg:
    return Leg(mode=mode, distance_km=round(km, 2), time_min=ZERO, heuristic=heuristic)


def candidates(req: TripRequest, ctx: TripContext, data: dict[str, Any]) -> tuple[list[Candidate], Provenance]:
    """Returns the candidates (each with its own distance provenance) and the car-distance
    provenance, which also sizes the heuristic metro and bus legs."""
    allowed = lambda m: m not in ctx.excluded  # noqa: E731
    dist: dict[str, tuple[float, Provenance]] = {}

    def by_profile(profile: str) -> tuple[float, Provenance]:
        if profile not in dist:   # one OSRM call per profile per request
            dist[profile] = road_distance_km(req.origin, req.destination, data, profile=profile)
        return dist[profile]

    km, prov = by_profile("car")
    out: list[Candidate] = []

    for mode, label in [(Mode.cab, "Cab"), (Mode.auto, "Auto"), (Mode.bike_taxi, "Bike taxi")]:
        if allowed(mode):
            mkm, mprov = by_profile(PROFILE_FOR_MODE[mode])
            out.append(Candidate(id=f"{mode.value}_direct", label=label, legs=[_leg(mode, mkm)],
                                 provenance=[mprov]))

    if km <= 2.5:
        wkm, wprov = by_profile("foot")
        out.append(Candidate(id="walk_direct", label="Walk", legs=[_leg(Mode.walk, wkm)],
                             provenance=[wprov]))

    arrive_by = req.time_mode == TimeMode.arrive_by and req.time is not None
    when = (req.time if req.time.tzinfo else req.time.replace(tzinfo=TZ)).astimezone(TZ) if arrive_by else ctx.when
    routed = transit.candidates(
        req.origin, req.destination, when, arrive_by,
        allow_metro=allowed(Mode.metro), allow_bus=allowed(Mode.bus), allow_auto=allowed(Mode.auto),
        road_km=lambda a, b: road_distance_km(a, b, data, profile="car")[0])
    if routed:
        out.extend(routed)
    else:
        out.extend(_heuristic_transit(km, prov, allowed, data))
    return out, prov


def _heuristic_transit(km: float, prov: Provenance, allowed: Any, data: dict[str, Any]) -> list[Candidate]:
    """Metro and bus shapes assumed from the road distance, used when OpenTripPlanner is unavailable."""
    out: list[Candidate] = []
    mh = data["metro_heuristic"]
    if allowed(Mode.metro) and km >= mh["min_trip_km"]:
        rail = km * mh["rail_share"]
        acc = mh["access_km"]
        out.append(Candidate(id="metro_walk", label="Walk + Metro + Walk", legs=[
            _leg(Mode.walk, acc, True), _leg(Mode.metro, rail, True), _leg(Mode.walk, acc, True)],
            provenance=[prov]))
        if allowed(Mode.auto):
            out.append(Candidate(id="metro_auto", label="Auto + Metro + Auto", legs=[
                _leg(Mode.auto, acc, True), _leg(Mode.metro, rail, True), _leg(Mode.auto, acc, True)],
                provenance=[prov]))

    if allowed(Mode.bus) and km >= 2:
        out.append(Candidate(id="bus", label="Walk + Bus + Walk", legs=[
            _leg(Mode.walk, 0.4, True), _leg(Mode.bus, km, True), _leg(Mode.walk, 0.4, True)],
            provenance=[prov]))
    return out
