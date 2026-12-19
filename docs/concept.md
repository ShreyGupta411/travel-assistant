# Personal travel assistant — concept and boundaries

Dec 17, 2026 · @Shrey Gupta

## Overview

The product is a personal travel assistant made of cooperating agents. Its first agent suggests alternative routes that beat the user’s current way of travelling within limits the user sets on cost, time and comfort.

**Problem statement.** A commuter knows the cost, time and comfort of their current travel mode. They also know what they would accept: a maximum cost, a maximum time and a minimum comfort. The assistant finds routes that fit inside those limits and are better than the current mode on at least one criterion. It shows the trade-off for each option in one line.

**What makes it different from a maps app:**

- Comfort is a first-class criterion. It is personal, and it changes with weather and time of day.
- Group travel is supported. Constraints and costs are combined across everyone travelling together.
- The baseline is learned from transport receipt emails, so the user does not have to type it in.
- Suggestions can be proactive, not only on demand.

## Scope and MVP boundaries

The MVP covers one city, five modes and single travellers, and runs in static mode wherever live APIs are unavailable. Group travel is the first addition after it.

| Area | MVP (in scope) | Later (out of scope for MVP) |
| --- | --- | --- |
| Geography | Delhi | Multi-city, intercity |
| Modes | Metro, bus, auto, cab, bike taxi | Rail, rental, own vehicle |
| Travellers | Single traveller | Groups, then groups from different origins (meeting point) |
| Time | Leave now, depart at, arrive by | Flexible window with the best slot suggested |
| Comfort | Base comfort per mode with weather and time-of-day multipliers | Multipliers learned from each user’s behaviour |
| Disruptions | Cached news and official alerts per corridor | Live crowding data |
| Baseline input | Manual entry plus receipts forwarded by email | Direct inbox access (Gmail, Outlook) |
| Triggers | On demand | Proactive suggestions (new receipt, disruption on a known commute, scheduled check) |
| Planner | Fixed staged workflow | LLM-driven path for multi-stop and free-form requests |

Booking and payment are out of scope throughout. The assistant recommends routes; the user books them in the provider’s own app.

## User inputs

Inputs come from the trip request, from the user’s saved profile, and from transport receipts the mail reader has processed.

| Input | Description | Source |
| --- | --- | --- |
| Origin and destination | Addresses or saved places (Home, Office) | Trip request |
| Time mode | Leave now, depart at a time, or arrive by a deadline | Trip request |
| Current mode baseline | Cost, time and comfort of the user’s usual mode for this trip | Receipts, or manual entry |
| Cost limit (C\_max) | Highest acceptable cost | Trip request or profile |
| Time limit (T\_max) | Longest acceptable travel time | Trip request or profile |
| Comfort floor (K\_min) | Lowest acceptable comfort score | Trip request or profile |
| Base comfort per mode | The user’s own comfort rating for each mode | General default; the user is invited to personalise it in their 2nd or 3rd session |
| Group | Number of people, each member’s limits, needs such as elderly travellers, children or luggage | Trip request |

**Time handling.** Arrive-by plans backwards from the deadline. Traffic APIs generally take a departure time for road modes, so the planner guesses a departure, queries, and adjusts once or twice. Arrive-by plans use a pessimistic travel time (beaten on 80–90% of days), taken from the spread in the user’s receipt history.

Time of day also changes fare (night tariffs, surge, off-peak metro discounts) and availability (last metro, bus hours, bike-taxi supply at night).

**Group handling.** Members’ limits are merged into one effective set: the lowest budget, the highest comfort floor, and every accessibility need. Cost is computed both per person and for the whole group, because a shared cab can be cheaper per head than public transport for four people.

## Decision model

A route qualifies when it meets all three limits and beats the baseline on at least one criterion. The assistant shows the qualifying routes that no other route beats on all three at once (the Pareto set), usually 2–4 options.

**Constraints:** cost ≤ C\_max, time ≤ T\_max, comfort ≥ K\_min.

**Output for each option:** a one-line trade-off against the baseline, e.g. “₹40 cheaper, 10 min slower, similar comfort.”

**No route qualifies:** the planner relaxes the search up to twice: more modes, departure shifted by ±15 min, a wider walking radius. If nothing passes, it shows the closest misses and names the limit that failed (“best is 52 min against your 45”).

### Comfort model

Comfort is computed per leg from the user’s base comfort for the mode, multiplied by context factors:

```latex
\text{comfort}(leg) = \text{base}_{user,mode} \times \prod_{c \in context} m(c, mode)
```

A multiplier of 0 is a veto: the mode is excluded entirely.

Default multipliers (to be tuned per city and learned per user):

| Context | Bike taxi | Auto | Walk leg (>5 min) | Non-AC bus | AC cab / metro |
| --- | --- | --- | --- | --- | --- |
| Raining | 0 | 0.8 | 0.5 | 0.8 | 1.0 |
| Heat (>38 °C) | 0.6 | 0.7 | 0.6 | 0.6 | 1.0 |
| Cold night (<10 °C) | 0.5 | 0.8 | 0.8 | 0.9 | 1.0 |
| Late night / early morning | 0.6 | 0.8 | 0.6 | 0.8 | 1.0 |
| Poor AQI / fog | 0.5 | 0.7 | 0.6 | 0.8 | 1.0 |

Rules:

- Context comes from the forecast for the trip window, not current conditions.
- Each leg’s score is weighted by its duration. A 2-minute walk in rain barely matters; a 15-minute walk does.
- Trip comfort blends the worst leg with the duration-weighted average, so one miserable leg cannot be hidden by the rest.
- Late-night scoring also reflects safety: long walks, poorly lit stretches and empty interchanges are penalised more. User-set safety preferences are out of scope.
- Weather also changes time (slower traffic in rain) and fare (surge), so the weather lookup feeds all three criteria.

## Agent architecture

A planner coordinates four specialist agents. Two inputs feed it: the trip request and the mail reader’s trip history.

*Diagram: Two inputs feed one planner, which runs four agents before ranking (agent architecture · 2 inputs, planner, 4 agents, ranker)*

The planner calls the agents in cost order (see Planner orchestration), and the ranker produces the final options.

| Agent | Responsibility | Data sources |
| --- | --- | --- |
| Planner | Builds the effective request, runs the staged workflow, applies fallbacks | Outputs of all other agents |
| Mail reader | Turns receipt emails into trip records, baseline and preferences | Forwarded receipts (MVP), inbox access (later) |
| Route | Generates multimodal candidate routes as lists of legs | Self-hosted OSRM and OpenTripPlanner, GTFS feeds, GPS |
| Disruptions | Finds congestion, civil works and closures on the corridor | News, official traffic and metro channels, civic portals |
| Fare | Computes cost per leg, per person and for the group | Stored fare tables, cab fare APIs, receipt history |
| Comfort | Scores each leg from base comfort, weather and time of day | Weather forecast, service ratings, user profile |
| Ranker | Applies limits, builds the Pareto set, writes trade-off lines | Enriched candidates and the baseline |

## Planner orchestration

The planner is a fixed, staged workflow, not a free-form LLM loop. Ranking is plain code so results are repeatable and testable. LLMs are used only at the edges: parsing free-text requests and writing the one-line explanation of each option.

**Ordering principle.** Checks run in order of how many candidates they eliminate per unit of cost. Free local checks and vetoes run first; paid live APIs run last, and only on the few routes that will be shown.

| Stage | What runs | Cost | Effect |
| --- | --- | --- | --- |
| 0 | Build the effective request (profile, receipts, group merge). Weather forecast (cached per city per hour), time-of-day rules, service hours | Near zero | Vetoes whole modes before routing, e.g. no bike-taxi legs when it is raining |
| 1 | Route agent generates 5–15 multimodal candidates, with vetoed modes excluded | Moderate | Fewer, better candidates |
| 2 | Fare from stored tables, comfort from the formula, rough travel times | Free (local) | Hard filters remove most candidates |
| 3 | Disruption overlay (cached per corridor, 10–15 min) | Low | Adds delay to affected legs or removes them |
| 4 | Live traffic ETA and live cab fare and surge, top 3–5 only; skipped in static mode | High | Final accuracy on the options shown |
| 5 | Hard filter, Pareto ranking against the baseline, explanation | Free, plus one LLM call | Ranked options with trade-offs |

**Safe pruning.** Stages 2 and 3 drop a candidate only if its best-case estimate (lowest plausible fare, fastest plausible time) still breaks a limit. Rough estimates cannot discard a route that live data would have kept.

**Adaptive ordering.** Each stage logs how many candidates it removes and what it costs. The order can change by city and season if the measurements show a different stage filters more.

**Agent contracts.** Every agent returns typed data, not prose. Each value carries a confidence level (live, cached, or inferred) and a freshness timestamp with its source. The ranker discounts uncertain values, and the interface marks estimates.

**Latency and fallbacks.** The total budget is about 4 seconds, with a timeout per agent. A slow or failed agent falls back to cached data rather than blocking the answer.

| Agent | Fallback | Cache lifetime |
| --- | --- | --- |
| Route | Cached routes for the origin, destination and time slot | Hours |
| Disruptions | Assume none and note that live alerts are unavailable | 10–15 min |
| Fare | Stored fare tables and receipt history | Days to weeks |
| Comfort | Default score for the mode and time of day | Daily |

**Triggers.** The same workflow runs in two ways:

- **On demand:** the user asks for a trip.
- **Proactive:** a new receipt on a known commute, a disruption on a corridor the user travels daily, or a scheduled check before their usual departure. A notification is sent only if the alternative beats the baseline by at least 30%. This margin is configurable from the backend per launch city and per user.

## Static mode

When live APIs are unavailable or not partnered with us, the assistant still answers. It uses average fares and times from official published sources, stored tables and the user’s receipt history, and marks every figure as an estimate.

**Data modes**, set from the backend per city and per agent:

| Mode | When used | Behaviour |
| --- | --- | --- |
| Live | Live API available and partnered | Live ETA and fares for the shortlist (stage 4) |
| Hybrid | Some live sources available | Live where available, static for the rest; this is also the automatic fallback when a live call fails |
| Static | No live sources, or switched off to save cost | Stages 0–3 only, all figures from stored data |

**Static sources by criterion**

| Criterion | Mode | Static source |
| --- | --- | --- |
| Time | Metro | Official timings, frequency and station-to-station journey times, plus GTFS where published |
| Time | Bus | Published schedules and GTFS |
| Time | Cab, auto, bike taxi | Map distance × average speed per corridor and time slot, built from receipt history, with peak-hour factors |
| Cost | Metro | Official fare chart |
| Cost | Bus | Official fare slabs (AC and non-AC) |
| Cost | Auto | Government-notified tariff, including night charges |
| Cost | Cab, bike taxi | Averages from receipts per distance band and time slot; notified fare rules where they exist |
| Comfort | All | Unchanged formula; seasonal weather profile by month and time of day if no forecast is available |
| Disruptions | All | News and official channels when reachable; otherwise skipped, and the result says so |

**How results change**

- Whenever any figure comes from static data, the results show the message “Using Available Sources instead of Live data”. Each figure is shown as a range with an “estimated” label, e.g. 35–50 min, ₹180–240.
- Arrive-by plans use the pessimistic end of the time range plus a buffer.
- When two options’ ranges overlap by at least half of the narrower range on a criterion, the ranker treats them as tied on it rather than inventing a winner.
- Proactive alerts fire only when the 30% margin holds even at the pessimistic end of the range.

**Keeping static data current.** Each table is versioned and stores its source and effective date. Fare charts and tariffs are rechecked monthly and updated when a new notification is published. Speed profiles refresh as new receipts arrive.

## Mail reader pipeline

The mail reader turns transport receipt emails into structured trip records. These records fill in the baseline automatically and reveal the user’s real preferences. Sources include radio taxi, ride-hailing, metro card top-up, bus and rail booking emails.

**Fields extracted:** pickup and drop, date and time, duration, distance, fare breakdown (base, surge, tolls, waiting), vehicle class (sedan, hatchback, AC or non-AC), provider, and driver rating or route map when present.

**Steps:**

1. **Filter.** Only emails from an allowlist of transport sender domains and subject patterns are fetched. The rest of the inbox is never read.
2. **Extract.** Per-provider templates handle the MVP senders: Rapido, Uber and Ola. LLM extraction into a fixed JSON schema handles the long tail, including PDF and image receipts.
3. **Normalise.** Addresses are geocoded and matched to saved places. A trip that appears as both a booking and an invoice is stored once.
4. **Store.** Each trip record carries a confidence score. Low-confidence records ask the user to confirm.

**What the records are used for:**

- **Baseline:** “You take a cab Home to Office about 4 times a week, ₹380 on average, 42 min.”
- **Comfort preferences:** a user who always picks a sedan or AC shows their real comfort floor; one who switches from bike taxi to cab when it rains shows their rain multiplier.
- **Travel-time spread:** actual durations per corridor and time slot, used for arrive-by planning.
- **Proactive suggestions:** an expensive recurring trip with a cheaper qualifying alternative.
- **Group hints:** shared rides and split fares show who the user regularly travels with.

**MVP approach.** Each user gets a forwarding address. They set up a filter that forwards receipts to it. This avoids OAuth and restricted mail scopes and shows the user exactly what they share. Direct inbox access comes later.

**Monitoring.** Extraction failure rates are tracked per sender, because receipt formats change without notice.

## Data, privacy and compliance

The main risks are third-party terms of use, mail access approval, and handling personal travel data under India’s DPDP Act.

| Area | Approach | Risk to manage |
| --- | --- | --- |
| Routing and traffic | Self-hosted OSRM on OpenStreetMap for roads; OpenTripPlanner with GTFS for metro and bus | Server hosting and map updates; OpenStreetMap data requires attribution; no live traffic |
| Fares | Fare tables stored as versioned data and refreshed on a schedule | Scraping live pages is brittle and may breach site terms |
| Disruptions | News RSS, official traffic police and metro channels, civic portals; LLM extracts place, nature and duration | Mapping free text to a location is noisy |
| Ratings | Third-party ratings where terms allow; in-app ratings from users | Review reuse is restricted; own ratings become the long-term asset |
| Mail access | Forwarding address for the MVP | Direct Gmail read access is a restricted scope needing Google verification and a security assessment |
| Personal data | Explicit consent for this specific purpose; store only extracted fields, not raw emails; easy deletion | DPDP Act obligations on consent, purpose limitation and erasure |

## Decisions and next steps

Delhi is the launch city, and the MVP reads receipts from Rapido, Uber and Ola.

**Decisions**

| Question | Decision |
| --- | --- |
| Launch city | Delhi |
| Receipt senders for the MVP | Rapido, Uber, Ola |
| Base comfort per mode at onboarding | Start from a general default. In the user’s 2nd or 3rd session, an in-app notification invites them to personalise it |
| Margin for proactive notifications | Configurable from the backend per launch city and per user. Default: the alternative must be at least 30% better than the baseline |
| Late-night safety preferences | Out of scope |
| Routing engine | Self-hosted open source: OpenStreetMap with OSRM for road routes, OpenTripPlanner with GTFS for metro and bus. No live traffic, so road times come from static speed profiles; a paid traffic API can be added later for Live mode |
| Client app | Flutter, one codebase for Android and iOS |

**Next steps before development**

- [x] Choose the launch city: Delhi
- [x] Pick the receipt senders: Rapido, Uber, Ola
- [ ] Set up OSRM and OpenTripPlanner on Delhi OpenStreetMap data; check GTFS availability and licence for metro and buses, fare tables, official disruption channels
- [ ] Draft Delhi’s comfort multiplier table, covering winter fog and AQI and summer heat
- [ ] Define the typed schemas: trip request, candidate route and legs, agent outputs with confidence and freshness
- [ ] Build extraction templates for Rapido, Uber and Ola receipts
- [ ] Add backend config for the notification margin, per city and per user, defaulting to 30%
- [ ] Design the in-app notification that invites users to personalise comfort
- [ ] Write the consent and data-retention policy
