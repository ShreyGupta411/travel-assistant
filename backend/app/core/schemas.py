"""Typed contracts shared by the API, the planner and the agents."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import NamedTuple, Optional

from pydantic import BaseModel, Field


class Point(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class Mode(str, Enum):
    walk = "walk"
    metro = "metro"
    bus = "bus"
    auto = "auto"
    cab = "cab"
    bike_taxi = "bike_taxi"


class TimeMode(str, Enum):
    now = "now"
    depart_at = "depart_at"
    arrive_by = "arrive_by"


class Limits(BaseModel):
    cost_max: float = Field(gt=0, description="Highest acceptable cost per person, INR")
    time_max_min: float = Field(gt=0, description="Longest acceptable travel time, minutes")
    comfort_min: float = Field(ge=0, le=1, description="Lowest acceptable comfort score, 0..1")


class Baseline(BaseModel):
    """The user's current way of making this trip."""
    mode: Mode
    cost: float
    time_min: float
    comfort: float = Field(ge=0, le=1)


class WeatherInput(BaseModel):
    """Forecast for the trip window. Optional: lets the app or tests set conditions explicitly."""
    raining: bool = False
    temp_c: Optional[float] = None
    aqi: Optional[int] = None
    fog: bool = False


class TripRequest(BaseModel):
    origin: Point
    destination: Point
    time_mode: TimeMode = TimeMode.now
    time: Optional[datetime] = Field(None, description="Departure or arrival time; ignored for 'now'")
    limits: Limits
    baseline: Optional[Baseline] = None
    group_size: int = Field(1, ge=1, le=8)
    weather: Optional[WeatherInput] = None


class Range(BaseModel):
    low: float
    high: float

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2

    def __add__(self, other: "Range") -> "Range":
        return Range(low=self.low + other.low, high=self.high + other.high)

    def scaled(self, factor: float) -> "Range":
        return Range(low=self.low * factor, high=self.high * factor)


class Provenance(BaseModel):
    """Where a value came from: every agent output carries one."""
    source: str
    confidence: str = Field(description="live | cached | inferred")
    as_of: Optional[str] = None


class RoadTime(NamedTuple):
    """A road trip timed by a traffic service."""
    minutes: float
    km: float
    kind: str                                # "live" or "typical" traffic


class Leg(BaseModel):
    mode: Mode
    distance_km: float
    time_min: Range
    cost: Range = Range(low=0, high=0)      # per vehicle (shared modes) or per person (transit)
    comfort: float = 1.0
    heuristic: bool = False                  # True when the leg shape is assumed, not routed
    # Set when the leg comes from a timetable router (OpenTripPlanner): the scheduled in-vehicle
    # or walking minutes, the line, and the boarding and alighting stops.
    scheduled_min: Optional[float] = None
    line: Optional[str] = None
    from_name: Optional[str] = None
    to_name: Optional[str] = None
    # Where the leg begins and ends: for traffic times, and for map links in the app. A missing name
    # with a point means the trip's own origin or destination.
    start: Optional[Point] = None
    end: Optional[Point] = None
    # Set by the traffic agent: minutes on the road, and whether they rest on "live" or "typical" traffic.
    traffic_min: Optional[float] = None
    traffic: Optional[str] = None


class Candidate(BaseModel):
    id: str
    label: str
    legs: list[Leg]
    time_min: Range = Range(low=0, high=0)
    cost_per_person: Range = Range(low=0, high=0)
    cost_group: Range = Range(low=0, high=0)
    comfort: float = 0.0
    provenance: list[Provenance] = []
    estimated: bool = True
    leave_by: Optional[datetime] = None


class PlanOption(BaseModel):
    candidate: Candidate
    tradeoff: str


class PlanResponse(BaseModel):
    request_id: str
    data_mode: str
    notice: Optional[str] = None
    attribution: Optional[str] = None        # must be shown whenever it is set
    vetoed_modes: list[Mode] = []
    options: list[PlanOption] = []
    closest_misses: list[PlanOption] = []
    failed_limit: Optional[str] = None
