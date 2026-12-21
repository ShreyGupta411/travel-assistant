#!/usr/bin/env bash
# Refreshes metro and bus data end to end. Run from anywhere:
#   1. download the GTFS feeds              (fetch_gtfs.sh)
#   2. rebuild the OTP graph                (OTP is stopped first: building needs a 5 GB heap)
#   3. restart OTP and wait until it answers
#   4. rebuild the place-name list for search (../geocoder/export_names.sh), which takes
#      metro station names from the running OTP; the backend reads it on its next start
# Afterwards set TRANSIT_DATA_AS_OF in .env to the date in data/gtfs.as_of and restart the backend.
set -euo pipefail
cd "$(dirname "$0")"
ROOT=$(cd ../.. && pwd)
OTP_IMAGE=opentripplanner/opentripplanner:2.10.0
OTP_URL=${OTP_URL:-http://localhost:8080}

./fetch_gtfs.sh

docker compose -f "$ROOT/docker-compose.yml" --profile transit stop otp
docker run --rm -e JAVA_TOOL_OPTIONS=-Xmx5g -v "$PWD/data:/var/opentripplanner" "$OTP_IMAGE" --build --save
docker compose -f "$ROOT/docker-compose.yml" --profile transit up -d otp

echo "waiting for OTP to load the new graph..."
for _ in $(seq 1 60); do
  if curl -fsS "$OTP_URL/otp/gtfs/v1" -H 'Content-Type: application/json' \
       -d '{"query":"{ feeds { feedId } }"}' >/dev/null 2>&1; then
    break
  fi
  sleep 5
done   # if OTP never answers, export_names.sh fails and says so

"$ROOT/infra/geocoder/export_names.sh"
echo "done: set TRANSIT_DATA_AS_OF=$(cut -d' ' -f1 data/gtfs.as_of) in .env and restart the backend"
