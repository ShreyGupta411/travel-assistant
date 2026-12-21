#!/usr/bin/env bash
# Downloads the Geofabrik India "Northern Zone" and "Central Zone" extracts, clips each to Delhi NCR
# and merges them. Both are needed: Delhi, Gurugram and Faridabad are in the Northern Zone, while
# Noida, Greater Noida and Ghaziabad (Uttar Pradesh) are in the Central Zone.
# Output: infra/osm/delhi-ncr.osm.pbf (used by infra/osrm/prepare.sh and OpenTripPlanner).
# Usage: ./fetch.sh            (REFRESH=1 ./fetch.sh to re-download; Geofabrik updates daily)
# OpenStreetMap data is (c) OpenStreetMap contributors, ODbL: the app must show this attribution.
set -euo pipefail
cd "$(dirname "$0")"

BASE="https://download.geofabrik.de/asia/india"
ZONES="northern-zone central-zone"
OUT="delhi-ncr.osm.pbf"
# Delhi NCR core: Delhi, Gurugram, Faridabad, Noida, Greater Noida, Ghaziabad (lon/lat).
BBOX="76.80,28.25,77.65,28.95"

for z in $ZONES; do
  src="$z-latest.osm.pbf"
  if [ ! -f "$src" ] || [ -n "${REFRESH:-}" ]; then
    curl -fSL -o "$src" "$BASE/$src"
  fi
  expected="$(curl -fsSL "$BASE/$src.md5" | cut -d' ' -f1)"
  actual="$(md5 -q "$src" 2>/dev/null || md5sum "$src" | cut -d' ' -f1)"
  [ "$expected" = "$actual" ] || { echo "Checksum mismatch for $src" >&2; exit 1; }
done

# osmium runs in a throwaway container so nothing needs installing on the host.
# The data date (the older of the two zones) goes into provenance via ROUTING_DATA_AS_OF.
docker run --rm -e DEBIAN_FRONTEND=noninteractive -v "$PWD:/osm" -w /osm debian:stable-slim sh -c '
  set -e
  apt-get update -qq && apt-get install -y -qq osmium-tool >/dev/null 2>&1
  for z in '"$ZONES"'; do
    osmium extract --bbox '"$BBOX"' --strategy smart --overwrite -o "ncr-$z.osm.pbf" "$z-latest.osm.pbf"
    osmium fileinfo -g header.option.osmosis_replication_timestamp "$z-latest.osm.pbf"
  done | sort | head -1 > delhi-ncr.as_of
  osmium merge --overwrite -o '"$OUT"' ncr-*.osm.pbf
  rm -f ncr-*.osm.pbf
  osmium fileinfo -e '"$OUT"' | grep -E "Number of (nodes|ways|relations)"'

echo "Wrote $PWD/$OUT (OpenStreetMap data as of $(cat delhi-ncr.as_of))"
