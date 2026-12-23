"""The planner: a fixed staged workflow, cheapest checks first.

Stage 0  context: slot, weather conditions, vetoes, service hours   (free)
Stage 1  route candidates, vetoed modes excluded                     (OSRM, OTP or estimate;
         with traffic on, up to 3 TomTom requests to choose where to leave the metro)
Stage 2  static time, fare and comfort; optimistic pruning           (free, local)
Stage 3  disruption overlay                                          (TODO)
Stage 4  traffic times for the road legs of the top options          (skipped in static mode)
Stage 5  hard filter, Pareto ranking, trade-off text
"""
from __future__ import annotations

from datetime import datetime, timedelta

from app.agents import context as context_agent
from app.agents import estimates, route, traffic
from app.config import STATIC_NOTICE, TRAFFIC_NOTICE, settings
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
    exit_times = None
    if traffic.enabled():
        reg.check_agent_call(inner, "traffic-agent")
        exit_times = lambda options: traffic.exit_times(options, req, ctx, now)  # noqa: E731
    cands, route_prov = route.candidates(req, ctx, data, exit_times)

    # Stage 2
    reg.check_agent_call(inner, "fare-agent")
    reg.check_agent_call(inner, "comfort-agent")
    cands = [c.model_copy(update={"provenance": (c.provenance or [route_prov]) + (
                 [traffic.provenance(c.legs, now)] if any(l.traffic for l in c.legs) else [])}) for c in cands]
    enriched = [estimates.enrich(c, ctx, data, req.group_size, base_comfort) for c in cands]
    enriched = [c for c in enriched if not ranking.is_baseline_itself(c, req.baseline)]
    survivors = [c for c in enriched if ranking.optimistic_ok(c, req.limits)]

    # Stage 3 (disruptions) is not built yet.

    # Stage 4: work out time, fare and comfort again for the candidates that got traffic times.
    if traffic.enabled():
        timed = traffic.refine(survivors, req, ctx, now)
        redone = {c.id: estimates.enrich(
                      c.model_copy(update={"legs": timed[c.id],
                                           "provenance": [p for p in c.provenance if not p.source.startswith("tomtom")]
                                           + [traffic.provenance(timed[c.id], now)]}),
                      ctx, data, req.group_size, base_comfort)
                  for c in cands if c.id in timed}
        enriched = [redone.get(c.id, c) for c in enriched]
        survivors = [redone.get(c.id, c) for c in survivors]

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

    shown = [o.candidate for o in resp.options + resp.closest_misses]
    if any(l.traffic for c in shown for l in c.legs):
        resp.notice = TRAFFIC_NOTICE
        resp.attribution = traffic.ATTRIBUTION
    elif any(c.estimated for c in shown):
        resp.notice = STATIC_NOTICE
    return resp
