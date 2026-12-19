#!/usr/bin/env bash
# Builds OSRM routing data for Delhi NCR, one profile at a time to save memory.
# Usage: ./prepare.sh /path/to/delhi.osm.pbf
# Get an extract covering Delhi NCR (e.g. clip the India / Northern Zone extract from Geofabrik
# with osmium, or export a Delhi extract from BBBike) and pass its path here.
set -euo pipefail

PBF="${1:?Pass the path to a Delhi NCR .osm.pbf file}"
HERE="$(cd "$(dirname "$0")" && pwd)"
IMG="ghcr.io/project-osrm/osrm-backend:latest"

for PROFILE in car foot twowheeler; do
  OUT="$HERE/data/$PROFILE"
  mkdir -p "$OUT"
  cp "$PBF" "$OUT/delhi.osm.pbf"
  # Two-wheeler uses the car profile for now; a tuned twowheeler.lua comes later.
  # The backend applies a two-wheeler speed factor on top.
  if [ "$PROFILE" = "twowheeler" ]; then LUA="/opt/car.lua"; else LUA="/opt/$PROFILE.lua"; fi
  echo "== $PROFILE: extract"
  docker run --rm -v "$OUT:/data" "$IMG" \
    osrm-extract -p "$LUA" /data/delhi.osm.pbf
  echo "== $PROFILE: partition + customize"
  docker run --rm -v "$OUT:/data" "$IMG" osrm-partition /data/delhi.osrm
  docker run --rm -v "$OUT:/data" "$IMG" osrm-customize /data/delhi.osrm
  rm "$OUT/delhi.osm.pbf"
done
echo "Done. Start with: docker compose --profile routing up -d"
