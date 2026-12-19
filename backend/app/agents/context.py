"""Context agent: time slot, weather conditions, mode vetoes and service hours (stage 0)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.config import settings
from app.core.schemas import Mode, TimeMode, TripRequest

TZ = ZoneInfo(settings.timezone)


@dataclass
class TripContext:
    when: datetime                       # local departure time used for slot and rules
    slot: str
    conditions: set[str] = field(default_factory=set)
    vetoed: set[Mode] = field(default_factory=set)       # comfort multiplier 0
    unavailable: set[Mode] = field(default_factory=set)  # outside service hours

    @property
    def excluded(self) -> set[Mode]:
        return self.vetoed | self.unavailable


def _in_hours(hour: int, span: list[int]) -> bool:
    start, end = span
    return start <= hour < end if start < end else (hour >= start or hour < end)


def time_slot(hour: int, data: dict[str, Any]) -> str:
    for name, span in data["time_slots"].items():
        if _in_hours(hour, span):
            return name
    return "offpeak"


def departure_time(req: TripRequest, now: datetime | None = None) -> datetime:
    now = (now or datetime.now(TZ)).astimezone(TZ)
    if req.time_mode == TimeMode.now or req.time is None:
        return now
    t = req.time if req.time.tzinfo else req.time.replace(tzinfo=TZ)
    t = t.astimezone(TZ)
    # For arrive-by, the slot is judged from a rough departure 45 min earlier;
    # the exact leave-by time is computed per option later.
    return t - timedelta(minutes=45) if req.time_mode == TimeMode.arrive_by else t


def build_context(req: TripRequest, data: dict[str, Any], now: datetime | None = None) -> TripContext:
    when = departure_time(req, now)
    hour = when.hour
    ctx = TripContext(when=when, slot=time_slot(hour, data))

    w = req.weather
    th = data["thresholds"]
    late = hour >= 22 or hour < 6
    if w and w.raining:
        ctx.conditions.add("raining")
    if w and w.temp_c is not None and w.temp_c >= th["heat_c"]:
        ctx.conditions.add("heat")
    if w and w.temp_c is not None and w.temp_c < th["cold_c"] and (hour >= 20 or hour < 8):
        ctx.conditions.add("cold_night")
    if late:
        ctx.conditions.add("late_night")
    if w and ((w.aqi is not None and w.aqi >= th["poor_aqi"]) or w.fog):
        ctx.conditions.add("poor_air")

    for cond in ctx.conditions:
        for mode, mult in data["comfort_multipliers"][cond].items():
            if mult == 0 and mode != "walk":
                ctx.vetoed.add(Mode(mode))

    for mode, span in data["service_hours"].items():
        if not _in_hours(hour, span):
            ctx.unavailable.add(Mode(mode))
    return ctx
