"""The planner: a fixed staged workflow, cheapest checks first.

Stage 0  context: slot, weather conditions, vetoes, service hours   (free)
Stage 1  route candidates, vetoed modes excluded                     (OSRM or estimate)
Stage 2  static time, fare and comfort; optimistic pruning           (free, local)
Stage 3  disruption overlay                                          (TODO)
Stage 4  live refinement of the top options                          (skipped in static mode)
Stage 5  hard filter, Pareto ranking, trade-off text
"""
from __future__ import annotations

from datetime import datetime, timedelta

from app.agents import context as context_agent
from app.agents import estimates, route
from app.config import STATIC_NOTICE, settings
from app.core.envelope import Envelope
from app.core.schemas import PlanOption, PlanResponse, TimeMode, TripRequest
from app.data import load_city
from app.planner import ranking
from app.registry.registry import Registry, get_registry

MAX_OPTIONS = 4


def plan(req: TripRequest, env: Envelope, *, now: datetime | None = None,
         registry: Registry | None = None, base_comfort: dict[str, float] | None = None) -> PlanResponse:
    reg = registry or get_registry()
    reg.check_agent_call(env, "planner")
    inner = env.as_caller("planner")
    data = load_city(settings.city)

    # Stage 0
    reg.check_agent_call(inner, "context-agent")
    ctx = context_agent.build_context(req, data, now)

    # Stage 1
    reg.check_agent_call(inner, "route-agent")
    cands, route_prov = route.candidates(req, ctx, data)

    # Stage 2
    reg.check_agent_call(inner, "fare-agent")
    reg.check_agent_call(inner, "comfort-agent")
    enriched = []
    for c in cands:
        c = c.model_copy(update={"provenance": c.provenance or [route_prov]})
        enriched.append(estimates.enrich(c, ctx, data, req.group_size, base_comfort))
    enriched = [c for c in enriched if not ranking.is_baseline_itself(c, req.baseline)]
    survivors = [c for c in enriched if ranking.optimistic_ok(c, req.limits)]

    # Stage 3 (disruptions) and stage 4 (live refinement) are not built yet.

    # Stage 5
    qualified = [c for c in survivors
                 if ranking.meets_limits(c, req.limits) and ranking.beats_baseline(c, req.baseline)]
    front = sorted(ranking.pareto(qualified), key=lambda c: ranking.sort_key(c, req.limits))[:MAX_OPTIONS]

    if req.time_mode == TimeMode.arrive_by and req.time is not None:
        arrive = req.time if req.time.tzinfo else req.time.replace(tzinfo=context_agent.TZ)
        front = [c.model_copy(update={"leave_by": arrive - timedelta(minutes=c.time_min.high + 5)})
                 for c in front]

    resp = PlanResponse(
        request_id=env.request_id,
        data_mode=settings.data_mode,
        vetoed_modes=sorted(ctx.vetoed, key=lambda m: m.value),
        options=[PlanOption(candidate=c, tradeoff=ranking.tradeoff(c, req.baseline)) for c in front],
    )

    if not front and enriched:
        scored = sorted(enriched, key=lambda c: ranking.miss_distance(c, req.limits)[0])[:2]
        _, worst = ranking.miss_distance(scored[0], req.limits)
        resp.failed_limit = ranking.miss_text(scored[0], req.limits, worst)
        resp.closest_misses = [PlanOption(candidate=c, tradeoff=ranking.tradeoff(c, req.baseline))
                               for c in scored]

    if any(o.candidate.estimated for o in resp.options + resp.closest_misses):
        resp.notice = STATIC_NOTICE
    return resp
