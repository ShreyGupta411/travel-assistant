"""Route agent: builds candidate routes as lists of legs (stage 1).

Uses self-hosted OSRM for road distances when configured; otherwise straight-line distance
times a detour factor. Metro and bus legs use a heuristic shape until OpenTripPlanner is
connected, and are marked heuristic.
"""
from __future__ import annotations

import math
from typing import Any

import httpx

from app.agents.context import TripContext
from app.config import settings
from app.core.schemas import Candidate, Leg, Mode, Point, Provenance, Range, TripRequest

ZERO = Range(low=0, high=0)


def haversine_km(a: Point, b: Point) -> float:
    r = 6371.0
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lng - a.lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def road_distance_km(a: Point, b: Point, data: dict[str, Any], osrm_url: str = "") -> tuple[float, Provenance]:
    url = osrm_url or settings.osrm_car_url
    if url:
        try:
            r = httpx.get(f"{url}/route/v1/driving/{a.lng},{a.lat};{b.lng},{b.lat}",
                          params={"overview": "false"}, timeout=1.5)
            r.raise_for_status()
            return r.json()["routes"][0]["distance"] / 1000, Provenance(source="osrm", confidence="cached")
        except (httpx.HTTPError, KeyError, IndexError):
            pass  # fall back to the estimate below
    km = haversine_km(a, b) * data["road_detour_factor"]
    return km, Provenance(source="straight-line x detour factor", confidence="inferred")


def _leg(mode: Mode, km: float, heuristic: bool = False) -> Leg:
    return Leg(mode=mode, distance_km=round(km, 2), time_min=ZERO, heuristic=heuristic)


def candidates(req: TripRequest, ctx: TripContext, data: dict[str, Any]) -> tuple[list[Candidate], Provenance]:
    km, prov = road_distance_km(req.origin, req.destination, data)
    allowed = lambda m: m not in ctx.excluded  # noqa: E731
    out: list[Candidate] = []

    for mode, label in [(Mode.cab, "Cab"), (Mode.auto, "Auto"), (Mode.bike_taxi, "Bike taxi")]:
        if allowed(mode):
            out.append(Candidate(id=f"{mode.value}_direct", label=label, legs=[_leg(mode, km)]))

    if km <= 2.5:
        out.append(Candidate(id="walk_direct", label="Walk", legs=[_leg(Mode.walk, km)]))

    mh = data["metro_heuristic"]
    if allowed(Mode.metro) and km >= mh["min_trip_km"]:
        rail = km * mh["rail_share"]
        acc = mh["access_km"]
        out.append(Candidate(id="metro_walk", label="Walk + Metro + Walk", legs=[
            _leg(Mode.walk, acc, True), _leg(Mode.metro, rail, True), _leg(Mode.walk, acc, True)]))
        if allowed(Mode.auto):
            out.append(Candidate(id="metro_auto", label="Auto + Metro + Auto", legs=[
                _leg(Mode.auto, acc, True), _leg(Mode.metro, rail, True), _leg(Mode.auto, acc, True)]))

    if allowed(Mode.bus) and km >= 2:
        out.append(Candidate(id="bus", label="Walk + Bus + Walk", legs=[
            _leg(Mode.walk, 0.4, True), _leg(Mode.bus, km, True), _leg(Mode.walk, 0.4, True)]))
    return out, prov
