# Travel assistant: project context for Claude Code

Personal travel assistant made of cooperating agents. The first agent suggests alternative routes
that fit the user's cost, time and comfort limits and beat how they travel now. Launch city: Delhi.
Long term, the app becomes a platform for many AI agents, so architecture choices favour that.

Full product concept (scope, decision model, comfort model, planner stages, static mode,
mail reader, compliance, decisions): @docs/concept.md

## Decisions made so far

**Product** (details in docs/concept.md)
- Modes in MVP: metro, bus, auto, cab, bike taxi. Booking and payment: assumed out of scope (not yet confirmed).
- Static mode is the default: estimates from official sources, tables and receipt history, shown as
  ranges with the notice "Using Available Sources instead of Live data".
- Receipt senders: Rapido, Uber, Ola, via a forwarding address (no Gmail OAuth in MVP).
- Proactive alert margin: 30% by default, configurable from the backend per city and per user.
- Base comfort: general defaults; users are invited to personalise in their 2nd or 3rd session.
- Late-night safety preferences: out of scope.

**Technology**
- App: Flutter (Dart), Android first; tested on a real Android phone over USB (`adb reverse tcp:8000 tcp:8000`).
- Backend: Python + FastAPI as a modular monolith; Redis-based job queue for background work.
- Protocols: REST/JSON app↔backend, SSE later for progressive results, FCM for push, gRPC only if services split.
- Data: PostgreSQL + PostGIS + TimescaleDB (+ pgvector later), Redis, MinIO for object storage.
- Routing: self-hosted OSRM (car, foot, two-wheeler) on OpenStreetMap + OpenTripPlanner with GTFS for metro and bus.
- Hosting: local first (developer Mac: Apple Silicon, 24 GB RAM, ~14 GB for Docker), Docker Compose now, k3s later.
  Everything must stay portable to any cloud: containers, config from env vars, standard protocols only
  (Postgres, Redis, S3 API), Terraform later. No provider-specific services in the core.
- LLM: called over the cloud, never hosted locally. All calls go through one LLM platform layer.

**LLM and agent platform (planned, not built)**
- Request path: agent → context builder → input guardrails → model router → LLM gateway → provider → output validator.
- Gateway: LiteLLM. Tracing, prompt versions, evals: Langfuse. Structured output: Pydantic / Instructor. Tools: MCP.
- Task registry (`backend/app/registry/tasks.yaml`): how one LLM call is made: model tier, output schema,
  context needs and token budget, cache rule, allowed agents, validators.
- Agent registry (`backend/app/registry/agents.yaml`): who may do what: capabilities, tools, data access,
  allowed callers, budget, version, fallback. Enforced on every agent call.
- Every call carries an Envelope (`backend/app/core/envelope.py`): request_id, caller, users, session, purpose, budget.
- Model tiers: 0 = no LLM (rules, templates), 1 = small, 2 = mid, 3 = frontier. Escalate only on validation failure.
- Hallucination rules: the LLM never supplies fares, times or distances; numbers in explanations must match
  structured results; receipts and news are untrusted input (no tool access during extraction).
- Multi-user safety: per-user data isolation (Postgres row-level security), per-user caches for personal data,
  one writer per kind of data (profile service), profile snapshots per request.

## Current status (milestone 1)

Built and tested:
- `backend/`: staged planner (context → candidates → static estimates → optimistic pruning → Pareto ranking
  → trade-off text), weather and time vetoes, group cost split, arrive-by leave-by times, closest misses,
  registry enforcement. 60 pytest tests pass.
- `mobile/`: Flutter trip form, place search and results screen (each step names its stop, minutes and distance, with a map link).
- `infra/`: docker-compose with profiles (`routing`, `transit`), DB schema with RLS, OSRM prepare script.

Known gaps:
- All fares and speeds in `backend/app/data/delhi.yaml` are PLACEHOLDERS; replace with official sources.
- OSRM runs locally (car, foot, two-wheeler on the car graph) from `infra/osm/fetch.sh` + `infra/osrm/prepare.sh`;
  without it, distances fall back to straight-line × 1.35. The OSM extract merges Geofabrik Northern + Central
  zones: Noida and Ghaziabad are in Central.
- Metro and bus journeys come from OTP 2.10 (`app/agents/transit.py`; GTFS from `infra/otp/fetch_gtfs.sh`: DMRC +
  DTC via the Mobility Database). Leg times use OTP scheduled minutes plus the city wait table; one metro fare per
  journey across interchanges. If OTP is unset or down, the heuristic metro and bus legs are used.
  DMRC timetables date from 2023 (calendar extended by us); NCRTC Rapid Rail is not loaded.
  Mixed journeys: metro part of the way, then bike taxi, auto or cab from the station along the line that
  gives the lowest rough time (pessimistic road speed); built in `transit._exits`, priced like any candidate.
  With traffic on, stations are grouped into corridors (OSRM routes to the destination sharing 60%+ of the road) and
  the best station of up to 3 corridors is timed by TomTom. The other stations are estimated at their corridor's speed,
  and only the best estimate is timed too, if it looks 2+ min quicker (`transit._pick_with_traffic`).
  With wide placeholder road ranges, the tie rule often ranks these (and direct bike taxi) below all-metro.
- Place search (`app/places.py`, `GET /v1/places/search`): saved places, then metro stations and bus stops
  from OTP, then a self-hosted Nominatim (compose profile `geocoding`, `GEOCODER_URL`) on the same NCR extract.
- Traffic times (stage 4, `app/agents/traffic.py`): TomTom times for the road legs of the best 5 candidates, about
  8 requests per search including the exit choice above. Off unless `DATA_MODE=hybrid` and `TOMTOM_API_KEY` are both set; automated tests use fake
  responses only (`TOMTOM_URL` can point at a fake server). Do not switch it on until the user says so.
  Requests are paced to TomTom's 5 per second per key (`traffic._Pace`, per process) and a 429 is retried once.
  TomTom's terms forbid storing results: never cache, log or save them. Failures fall back to static estimates.
- Not built: disruption overlay (stage 3), relaxed retries, mail reader,
  user accounts and DB access layer, LLM gateway, cold-start travel-time defaults beyond the YAML.

## Suggested next steps

1. Get `flutter run` working on the Android phone; fix any compile errors.
2. ~~Run OSRM on a Delhi NCR extract; per-mode OSRM distances~~ (done 2026-12-21). Tune a real two-wheeler profile later.
3. ~~Connect OpenTripPlanner and replace the heuristic metro and bus legs~~ (done 2026-12-21). Next: newer DMRC data, NCRTC.
4. Replace placeholder fares with official DMRC, DTC and auto tariff data (versioned, with source and date).
5. Add the database layer (users, saved places, comfort preferences, settings) with RLS.
6. Build the mail reader (forwarding mailbox → templates for Rapido, Uber, Ola → trip records).

## Conventions

- Run backend tests: `cd backend && pytest -q`. Keep ranking deterministic and covered by tests.
- Ranking ties: ranges count as tied only when they overlap by at least half of the narrower range.
  An option that is itself beaten never removes another (`ranking.pareto`).
- Every agent output carries provenance (source, confidence: live | cached | inferred, as_of).
- New agents must be added to agents.yaml before they can be called.
