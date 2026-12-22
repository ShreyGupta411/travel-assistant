# Place search data

- **Geocoder:** Nominatim (`docker compose --profile geocoding up -d`) imports `infra/osm/delhi-ncr.osm.pbf`
  on first start (about 2 minutes). After a new OSM extract, remove the `geocoderdata` volume so it re-imports.
- **Name list for typo-tolerant search:** `names.tsv`, built by `./export_names.sh` from the Nominatim
  database and the metro stations in OpenTripPlanner. The backend reads it from `PLACE_NAMES_PATH` once
  per start. It is generated, not committed.

Rebuild `names.tsv` whenever either source changes:
- GTFS refresh: `infra/otp/refresh.sh` does it as its last step.
- OSM refresh: after the geocoder re-import, run `./export_names.sh`, then restart the backend.
