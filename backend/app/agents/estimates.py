"""Static estimates for each leg: time (from speed profiles), fare (from tables) and comfort
(from base comfort x context multipliers). Stage 2: free, local, no network calls."""
from __future__ import annotations

import math
from typing import Any

from app.agents.context import TripContext
from app.core.schemas import Candidate, Leg, Mode, Provenance, Range

SHARED = {Mode.auto, Mode.cab, Mode.bike_taxi}


# ---------- time ----------
def leg_time(leg: Leg, ctx: TripContext, data: dict[str, Any]) -> Range:
    sp = data["speeds"]
    slot = ctx.slot
    km = leg.distance_km
    if leg.scheduled_min is not None and leg.mode in (Mode.walk, Mode.metro, Mode.bus):
        return _scheduled_time(leg, slot, data)
    if leg.mode == Mode.walk:
        t = km / sp["walk"] * 60
        return Range(low=t * 0.95, high=t * 1.1)
    if leg.mode == Mode.metro:
        t = km / sp["metro"] * 60
        s = sp["metro_spread"]
        base = Range(low=t * (1 - s), high=t * (1 + s))
    elif leg.mode == Mode.bus:
        t = km / sp["bus"][slot] * 60
        s = sp["road_spread"][slot]
        base = Range(low=t * (1 - s), high=t * (1 + s))
    elif leg.traffic_min is not None:
        # The low end credits two-wheelers for filtering through queues, as the static estimate does.
        t, s = leg.traffic_min, sp["traffic_spread"]
        filtering = sp["twowheeler_factor"][slot] if leg.mode == Mode.bike_taxi else 1
        base = Range(low=t / filtering * (1 - s), high=t * (1 + s))
    else:
        speed = sp["road"][slot]
        if leg.mode == Mode.bike_taxi:
            speed *= sp["twowheeler_factor"][slot]
        t = km / speed * 60
        s = sp["road_spread"][slot]
        base = Range(low=t * (1 - s), high=t * (1 + s))
    w = data["wait_min"][leg.mode.value]
    return base + Range(low=w[0], high=w[1])


def _scheduled_time(leg: Leg, slot: str, data: dict[str, Any]) -> Range:
    """Time for a leg routed on timetables (OpenTripPlanner). Timetables say nothing about traffic
    or crowding, so buses keep the road spread for the slot; waiting comes from the city table
    because published headways are older than the service actually run."""
    sp = data["speeds"]
    t = leg.scheduled_min or 0.0
    if leg.mode == Mode.walk:
        return Range(low=t * 0.95, high=t * 1.1)
    s = sp["metro_spread"] if leg.mode == Mode.metro else sp["road_spread"][slot]
    w = data["wait_min"][leg.mode.value]
    return Range(low=t * (1 - s), high=t * (1 + s)) + Range(low=w[0], high=w[1])


def _one_metro_fare(legs: list[Leg], data: dict[str, Any]) -> list[Leg]:
    """An interchange inside the metro is one journey: charge the slab for the total metro distance
    once, on the first metro leg of each unbroken run of metro legs (walks between lines included)."""
    out, run_start, run_km = list(legs), None, 0.0

    def close() -> None:
        if run_start is not None:
            v = _slab(run_km, data["fares"]["metro_slabs_km"])
            out[run_start] = out[run_start].model_copy(update={"cost": Range(low=v, high=v)})

    for i, leg in enumerate(legs):
        if leg.mode == Mode.metro:
            if run_start is None:
                run_start, run_km = i, 0.0
            else:
                out[i] = leg.model_copy(update={"cost": Range(low=0, high=0)})
            run_km += leg.distance_km
        elif leg.mode != Mode.walk:
            close()
            run_start = None
    close()
    return out


# ---------- fare ----------
def _slab(km: float, slabs: list[list[float]]) -> float:
    for upper, fare in slabs:
        if km <= upper:
            return float(fare)
    return float(slabs[-1][1])


def leg_cost(leg: Leg, ctx: TripContext, data: dict[str, Any]) -> Range:
    """Per vehicle for shared modes, per person for transit."""
    f = data["fares"]
    km = leg.distance_km
    if leg.mode == Mode.walk:
        return Range(low=0, high=0)
    if leg.mode == Mode.metro:
        v = _slab(km, f["metro_slabs_km"])
        return Range(low=v, high=v)
    if leg.mode == Mode.bus:
        return Range(low=_slab(km, f["bus"]["non_ac"]), high=_slab(km, f["bus"]["ac"]))
    if leg.mode == Mode.auto:
        a = f["auto"]
        v = a["base"] + max(0.0, km - a["base_km"]) * a["per_km"]
        if "late_night" in ctx.conditions:
            v *= a["night_multiplier"]
        return Range(low=v * (1 - a["spread"]), high=v * (1 + a["spread"]))
    c = f[leg.mode.value]  # cab, bike_taxi
    v = c["base"] + km * c["per_km"]
    return Range(low=v * c["spread_low"], high=v * c["spread_high"])


# ---------- comfort ----------
def leg_comfort(leg: Leg, ctx: TripContext, data: dict[str, Any], base: dict[str, float]) -> float:
    score = base.get(leg.mode.value, data["base_comfort"][leg.mode.value])
    if leg.mode == Mode.walk and leg.time_min.mid <= 5:
        return score                     # short walks are not penalised by weather
    for cond in ctx.conditions:
        score *= data["comfort_multipliers"][cond].get(leg.mode.value, 1.0)
    return score


def trip_comfort(legs: list[Leg]) -> float:
    """Blend of the duration-weighted average and the worst meaningful leg."""
    total = sum(l.time_min.mid for l in legs) or 1.0
    avg = sum(l.comfort * l.time_min.mid for l in legs) / total
    meaningful = [l.comfort for l in legs if l.time_min.mid > 5] or [l.comfort for l in legs]
    return round(0.5 * avg + 0.5 * min(meaningful), 3)


# ---------- whole candidate ----------
def _time_source(legs: list[Leg]) -> str:
    """Where the times came from, besides any traffic service (which has its own provenance)."""
    if any(l.scheduled_min is not None for l in legs):
        return "timetables (OpenTripPlanner) + static waits"
    if all(l.traffic_min is not None for l in legs):
        return "static waits"
    return "static speed profiles"


def enrich(c: Candidate, ctx: TripContext, data: dict[str, Any], group_size: int,
           base_comfort: dict[str, float] | None = None) -> Candidate:
    base_comfort = base_comfort or {}
    legs = []
    for leg in c.legs:
        leg = leg.model_copy(update={"time_min": leg_time(leg, ctx, data)})
        leg = leg.model_copy(update={"cost": leg_cost(leg, ctx, data),
                                     "comfort": leg_comfort(leg, ctx, data, base_comfort)})
        legs.append(leg)
    legs = _one_metro_fare(legs, data)

    time = Range(low=0, high=0)
    group = Range(low=0, high=0)
    for leg in legs:
        time = time + leg.time_min
        if leg.mode in SHARED:
            vehicles = math.ceil(group_size / data["capacity"][leg.mode.value])
            group = group + leg.cost.scaled(vehicles)
        else:
            group = group + leg.cost.scaled(group_size)

    def r(x: Range, nd: int = 0) -> Range:
        return Range(low=round(x.low, nd), high=round(x.high, nd))

    return c.model_copy(update={
        "legs": legs,
        "time_min": r(time),
        "cost_group": r(group),
        "cost_per_person": r(group.scaled(1 / group_size)),
        "comfort": trip_comfort(legs),
        "estimated": True,
        "provenance": c.provenance + [
            Provenance(source=data["fares"]["source"], confidence="inferred",
                       as_of=data["meta"]["effective_date"]),
            Provenance(source=_time_source(legs), confidence="inferred"),
        ],
    })
