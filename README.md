# Travel assistant: Delhi MVP (milestone 1)

Suggests alternative routes that fit your cost, time and comfort limits and beat how you travel now.
This milestone runs end to end in **static mode**: estimates from stored tables and speed profiles,
shown as ranges under the notice "Using Available Sources instead of Live data".

```
backend/   Python FastAPI: planner, agents, agent and task registries, tests
mobile/    Flutter app (Android first)
infra/     Database schema, OSRM and OpenTripPlanner setup
docker-compose.yml
```

## What works now

- `POST /v1/plan`: staged planner (context → candidates → static estimates → optimistic pruning → Pareto ranking → trade-off text)
- Weather and time rules: rain vetoes bike taxi, metro and bus closed outside service hours, night auto tariff, comfort multipliers
- Group travel: shared vehicles split per person, transit charged per person
- Arrive-by: a "leave by" time from the pessimistic end of each estimate
- Closest misses with the limit that failed when nothing qualifies
- Agent registry checks on every agent call (an unknown caller is refused)
- Flutter app: trip form with limits, baseline, group size and a rain test switch; results screen

## Not built yet

- Real routing: without OSRM the backend uses straight-line distance × 1.35; metro and bus legs are heuristic until OpenTripPlanner is connected (marked "est." in the app)
- Disruption overlay (stage 3), live refinement (stage 4), retries with relaxed limits
- Mail reader, user accounts, saved places, the database layer (schema is ready in `infra/db/init`)
- LLM gateway: the task registry defines the contracts, but no model is called yet

**All fares and speeds in `backend/app/data/delhi.yaml` are placeholders.** Replace them with the
official DMRC fare chart, DTC fares, the notified auto tariff and receipt averages before real users.

## Run on your Mac

Needs Docker Desktop (give it ~14 GB of memory), Python 3.12, and the Flutter SDK with Android tools.

### Backend only, quickest

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pytest -q                                   # 10 tests
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000/docs to try the API in the browser.

### Full local stack

```bash
cp .env.example .env
docker compose up -d --build                # db, redis, minio, api
docker compose ps
```

Routing, when you have a Delhi NCR `.osm.pbf` extract:

```bash
./infra/osrm/prepare.sh ~/Downloads/delhi.osm.pbf
# in .env set OSRM_CAR_URL=http://osrm-car:5000, then:
docker compose --profile routing up -d && docker compose up -d api
```

OpenTripPlanner: see `infra/otp/README.md`.

## Run the app on your Android phone

1. On the phone: Settings → About phone → tap "Build number" 7 times, then enable **USB debugging** in Developer options.
2. Connect it by USB and confirm the prompt on the phone. `flutter devices` should list it.
3. One-time setup:
   ```bash
   cd mobile
   ./setup_android.sh
   ```
4. Start the backend (either way above), then:
   ```bash
   adb reverse tcp:8000 tcp:8000              # phone's localhost:8000 → your Mac
   flutter run
   ```

**Over Wi-Fi instead of USB:** put the phone and Mac on the same network, find the Mac's IP
(`ipconfig getifaddr en0`), and run
`flutter run --dart-define=API_BASE_URL=http://<mac-ip>:8000`.

Plain HTTP is allowed in debug builds only; release builds will need HTTPS.

## Apple Silicon notes

- OpenTripPlanner runs on Java and works on arm64.
- If an image has no arm64 build, Docker runs it under emulation (slower). For OSRM, build the image locally if that's too slow.
