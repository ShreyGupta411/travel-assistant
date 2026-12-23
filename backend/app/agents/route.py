"""Route agent: builds candidate routes as lists of legs (stage 1).

Uses self-hosted OSRM for road distances when configured; otherwise straight-line distance
times a detour factor. Metro and bus journeys come from OpenTripPlanner when configured; if it
is unset, down or finds nothing, they fall back to a heuristic shape marked heuristic.
"""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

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


def road_distances_km(points: list[Point], to: Point, data: dict[str, Any], profile: str = "car") -> list[float]:
    """Road distances from many points to one, in a single OSRM table call; any distance OSRM
    cannot give falls back to straight-line x detour factor."""
    fallback = [haversine_km(p, to) * data["road_detour_factor"] for p in points]
    url = _osrm_url(profile)
    if not url or not points:
        return fallback
    coords = ";".join(f"{p.lng},{p.lat}" for p in [*points, to])
    try:
        r = httpx.get(f"{url}/table/v1/{profile}/{coords}", timeout=1.5, params={
            "sources": ";".join(str(i) for i in range(len(points))),
            "destinations": str(len(points)), "annotations": "distance"})
        r.raise_for_status()
        rows = r.json()["distances"]
        return [row[0] / 1000 if row and row[0] is not None else fb for row, fb in zip(rows, fallback)]
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
        return fallback


def road_paths(points: list[Point], to: Point) -> list[dict[tuple[int, int], float] | None]:
    """The car route from each point as road segments and their lengths, to see which points share
    a road. None for a point OSRM cannot route."""
    url = _osrm_url("car")
    if not url or not points:
        return [None] * len(points)

    def one(p: Point) -> dict[tuple[int, int], float] | None:
        try:
            r = client.get(f"{url}/route/v1/car/{p.lng},{p.lat};{to.lng},{to.lat}",
                           params={"overview": "false", "annotations": "nodes,distance"})
            r.raise_for_status()
            a = r.json()["routes"][0]["legs"][0]["annotation"]
            return dict(zip(zip(a["nodes"], a["nodes"][1:]), a["distance"])) or None
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
            return None

    with httpx.Client(timeout=1.5) as client, ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(one, points))


def rough_road_min(km: float, mode: Mode, ctx: TripContext, data: dict[str, Any]) -> float:
    """Pessimistic road time with waiting, only for choosing where to leave the metro: road times
    vary more than metro times, so a near-tie goes to staying on the train. The estimates agent
    works out the real ranges later."""
    sp = data["speeds"]
    speed = sp["road"][ctx.slot] * (sp["twowheeler_factor"][ctx.slot] if mode == Mode.bike_taxi else 1)
    wait = data["wait_min"][mode.value]
    return km / speed * 60 * (1 + sp["road_spread"][ctx.slot]) + wait[1]


def _leg(mode: Mode, km: float, heuristic: bool = False) -> Leg:
    return Leg(mode=mode, distance_km=round(km, 2), time_min=ZERO, heuristic=heuristic)


def candidates(req: TripRequest, ctx: TripContext, data: dict[str, Any],
               exit_times: Optional[transit.ExitTimes] = None) -> tuple[list[Candidate], Provenance]:
    """Returns the candidates (each with its own distance provenance) and the car-distance
    provenance, which also sizes the heuristic metro and bus legs. exit_times, when given, times
    road trips from a few metro stations with traffic, to choose where to leave the metro."""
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
            leg = _leg(mode, mkm).model_copy(update={"start": req.origin, "end": req.destination})
            out.append(Candidate(id=f"{mode.value}_direct", label=label, legs=[leg],
                                 provenance=[mprov]))

    if km <= 2.5:
        wkm, wprov = by_profile("foot")
        out.append(Candidate(id="walk_direct", label="Walk", legs=[
            _leg(Mode.walk, wkm).model_copy(update={"start": req.origin, "end": req.destination})],
                             provenance=[wprov]))

    arrive_by = req.time_mode == TimeMode.arrive_by and req.time is not None
    when = (req.time if req.time.tzinfo else req.time.replace(tzinfo=TZ)).astimezone(TZ) if arrive_by else ctx.when
    road_modes = [m for m in (Mode.bike_taxi, Mode.auto, Mode.cab) if allowed(m)]
    routed = transit.candidates(
        req.origin, req.destination, when, arrive_by,
        allow_metro=allowed(Mode.metro), allow_bus=allowed(Mode.bus), road_modes=road_modes,
        road_km=lambda pts, to, mode: road_distances_km(pts, to, data, PROFILE_FOR_MODE[mode]),
        road_min=lambda km, mode: rough_road_min(km, mode, ctx, data),
        road_paths=lambda pts: road_paths(pts, req.destination), exit_times=exit_times)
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
