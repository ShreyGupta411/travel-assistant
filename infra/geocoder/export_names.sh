#!/usr/bin/env bash
# Builds infra/geocoder/names.tsv: the name list the backend fuzzy-matches search text against
# ("mille" -> "Millennium City Centre Gurugram", "vipul square" -> "Vipul Tech Square").
#   OSM names, old names, alternative and short names from the Nominatim database, and
#   metro station names (with coordinates) from OpenTripPlanner's GTFS.
# Columns: alias <TAB> canonical name <TAB> weight <TAB> kind (osm | metro) <TAB> lat <TAB> lon
# Run after the geocoder import and the OTP build, and again whenever either is rebuilt:
#   docker compose --profile geocoding --profile transit up -d && infra/geocoder/export_names.sh
set -euo pipefail
cd "$(dirname "$0")"
OUT=names.tsv
OTP_URL=${OTP_URL:-http://localhost:8080}
CONTAINER=$(docker compose -f ../../docker-compose.yml ps -q geocoder)
[ -n "$CONTAINER" ] || { echo "geocoder container is not running" >&2; exit 1; }

# Weight: what kind of place it is (stations, localities, then malls, hospitals, colleges and
# landmarks: what people travel to), plus Nominatim importance (Wikipedia links, place rank).
docker exec "$CONTAINER" sh -c "sudo -u postgres psql -d nominatim -tA -F '$(printf '\t')' -c \"
  with names as (
    select n.key as kind, n.value as alias, coalesce(p.name->'name', n.value) as canonical,
           coalesce(p.importance, 0) + case
             when p.class = 'railway' and p.type in ('station', 'halt') then 0.5
             when p.class = 'public_transport' and p.type = 'station' then 0.5
             when p.class = 'place' and p.type in ('city', 'town', 'suburb', 'neighbourhood', 'quarter',
                                                   'village', 'locality') then 0.4
             when (p.class = 'shop' and p.type = 'mall')
               or (p.class = 'amenity' and p.type in ('hospital', 'university', 'college', 'bus_station'))
               or (p.class = 'tourism' and p.type in ('attraction', 'museum', 'hotel'))
               or (p.class = 'aeroway' and p.type in ('aerodrome', 'terminal'))
               or (p.class = 'leisure' and p.type in ('park', 'stadium'))
               or (p.class = 'landuse' and p.type in ('commercial', 'retail'))
               or p.class = 'office' then 0.3
             when p.class = 'highway' then 0.1
             else 0 end as importance
    from placex p, each(p.name) n
    where n.key in ('name', 'name:en', 'old_name', 'alt_name', 'short_name', 'official_name')
      and p.class not in ('boundary')
  )
  select replace(alias, E'\t', ' '), replace(canonical, E'\t', ' '),
         round(max(importance)::numeric, 5), 'osm', '', ''
  from names group by 1, 2\"" > "$OUT.tmp"

curl -fsS "$OTP_URL/otp/gtfs/v1" -H 'Content-Type: application/json' \
  -d '{"query":"{ stops { name vehicleMode lat lon } }"}' | python3 -c '
import json, sys
seen = set()
for s in json.load(sys.stdin)["data"]["stops"]:
    if s["vehicleMode"] in ("SUBWAY", "RAIL", "TRAM") and s["name"] not in seen:
        seen.add(s["name"])
        print("\t".join([s["name"], s["name"], "1", "metro", str(s["lat"]), str(s["lon"])]))
' >> "$OUT.tmp"
mv "$OUT.tmp" "$OUT"
echo "$(wc -l < "$OUT" | tr -d ' ') names -> infra/geocoder/$OUT"
