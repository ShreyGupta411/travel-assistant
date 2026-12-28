"""Filtering, Pareto ranking and trade-off text. Plain code: repeatable and testable."""
from __future__ import annotations

from app.core.schemas import Baseline, Candidate, Limits, Range

COMFORT_TIE = 0.05


def optimistic_ok(c: Candidate, limits: Limits) -> bool:
    """Stage 2 pruning: drop only if even the best case breaks a limit."""
    return (c.cost_per_person.low <= limits.cost_max
            and c.time_min.low <= limits.time_max_min
            and c.comfort >= limits.comfort_min)


def meets_limits(c: Candidate, limits: Limits) -> bool:
    return (c.cost_per_person.mid <= limits.cost_max
            and c.time_min.mid <= limits.time_max_min
            and c.comfort >= limits.comfort_min)


def beats_baseline(c: Candidate, b: Baseline | None) -> bool:
    if b is None:
        return True
    return (c.cost_per_person.mid < b.cost
            or c.time_min.mid < b.time_min
            or c.comfort > b.comfort + COMFORT_TIE)


def is_baseline_itself(c: Candidate, b: Baseline | None) -> bool:
    return b is not None and len(c.legs) == 1 and c.legs[0].mode == b.mode


TIE_OVERLAP = 0.5   # ranges overlapping by at least half of the narrower one count as a tie


def _compare(a: Range, b: Range) -> int:
    """-1 if a is clearly lower, 0 if tied, 1 if a is clearly higher."""
    overlap = min(a.high, b.high) - max(a.low, b.low)
    width = min(a.high - a.low, b.high - b.low)
    if width <= 0:
        tied = overlap >= 0          # a fixed value inside (or equal to) the other range
    else:
        tied = overlap / width >= TIE_OVERLAP
    if tied:
        return 0
    return -1 if a.mid < b.mid else 1


def _clearly_lower(a: Range, b: Range) -> bool:
    return _compare(a, b) == -1


def _not_higher(a: Range, b: Range) -> bool:
    return _compare(a, b) <= 0


def dominates(a: Candidate, b: Candidate) -> bool:
    not_worse = (_not_higher(a.cost_per_person, b.cost_per_person)
                 and _not_higher(a.time_min, b.time_min)
                 and a.comfort >= b.comfort - COMFORT_TIE)
    better = (_clearly_lower(a.cost_per_person, b.cost_per_person)
              or _clearly_lower(a.time_min, b.time_min)
              or a.comfort > b.comfort + COMFORT_TIE)
    return not_worse and better


def pareto(cands: list[Candidate]) -> list[Candidate]:
    """The options no other *kept* option beats. Ties make "beats" non-transitive: A can beat B and B
    beat C while A does not beat C. An option that is itself beaten therefore removes nothing,
    or C would vanish with nothing shown that is better. The result does not depend on input order."""
    kept: list[Candidate] = []
    left = list(cands)
    while left:
        best = [c for c in left if not any(dominates(o, c) for o in left if o is not c)]
        if not best:            # they beat each other in a circle: none is clearly worse
            best = left
        kept += best
        left = [c for c in left if not any(c is k or dominates(k, c) for k in best)]
    return [c for c in cands if any(c is k for k in kept)]


def sort_key(c: Candidate, limits: Limits) -> float:
    return c.cost_per_person.mid / limits.cost_max + c.time_min.mid / limits.time_max_min - c.comfort


def miss_distance(c: Candidate, limits: Limits) -> tuple[float, str]:
    """How far a candidate is from passing, and the limit it misses most."""
    misses = {
        "cost": max(0.0, c.cost_per_person.mid / limits.cost_max - 1),
        "time": max(0.0, c.time_min.mid / limits.time_max_min - 1),
        "comfort": max(0.0, (limits.comfort_min - c.comfort) / max(limits.comfort_min, 0.01)),
    }
    worst = max(misses, key=misses.get)
    return sum(misses.values()), worst


def _rng(r: Range, unit: str = "") -> str:
    lo, hi = round(r.low), round(r.high)
    return f"{unit}{lo}" if lo == hi else f"{unit}{lo}–{hi}"


def tradeoff(c: Candidate, b: Baseline | None) -> str:
    """Template explanation. Every number is taken from the candidate's own fields."""
    if b is None:
        return f"{_rng(c.cost_per_person, '₹')}, {_rng(c.time_min)} min, comfort {c.comfort:.2f}"
    parts = []
    dc = round(c.cost_per_person.mid - b.cost)
    parts.append("similar cost" if abs(dc) < 10 else f"₹{abs(dc)} {'cheaper' if dc < 0 else 'more'}")
    dt = round(c.time_min.mid - b.time_min)
    parts.append("similar time" if abs(dt) < 3 else f"{abs(dt)} min {'faster' if dt < 0 else 'slower'}")
    dk = c.comfort - b.comfort
    parts.append("similar comfort" if abs(dk) <= COMFORT_TIE else ("more comfortable" if dk > 0 else "less comfortable"))
    return ", ".join(parts)


def miss_text(c: Candidate, limits: Limits, worst: str) -> str:
    if worst == "time":
        return f"Best is {round(c.time_min.mid)} min against your {round(limits.time_max_min)}"
    if worst == "cost":
        return f"Best is ₹{round(c.cost_per_person.mid)} against your ₹{round(limits.cost_max)}"
    return f"Best comfort is {c.comfort:.2f} against your {limits.comfort_min:.2f}"
