# OpenTripPlanner data

Put these files in `infra/otp/data/` before starting the `transit` profile:

- `delhi-ncr.osm.pbf`: the same Delhi NCR extract used for OSRM (from `infra/osm/fetch.sh`)
- `dmrc-gtfs.zip`, `dtc-gtfs.zip`: Delhi Metro and Delhi Buses (DTC + DIMTS) GTFS. Run `./fetch_gtfs.sh`:
  it downloads them from the Mobility Database mirror (mdb-3668, mdb-3666; no sign-in needed), drops
  macOS metadata and extends the DMRC calendar, which ends 2025-12-31 in the published feed.
  DMRC timetables date from 2023, so newer stations are missing. NCRTC Rapid Rail is not included yet.
  Licence (Delhi Transport Stack, LicenceAgreement1.0): attribution to Transport Stack in the app,
  derivatives allowed, no redistribution of the raw feeds on their own, modified copies must say what
  changed (the script writes feed_info.txt and CHANGES.txt). Register an account before production use.

Build the graph once (about 30 s and a 5 GB heap; stop OSRM first if Docker has under 8 GB):

    docker run --rm -e JAVA_TOOL_OPTIONS=-Xmx5g -v "$PWD/infra/otp/data:/var/opentripplanner" opentripplanner/opentripplanner:2.10.0 --build --save

Then serve it with `docker compose --profile transit up -d` (uses a 4 GB heap).

**Refreshing the feeds:** run `infra/otp/refresh.sh`. It downloads the feeds, stops OTP, rebuilds the
graph, restarts OTP, then reruns `infra/geocoder/export_names.sh` so place search knows the current
metro stations. Then set `TRANSIT_DATA_AS_OF` in `.env` from `data/gtfs.as_of` and restart the backend.
Until OTP is running, the backend uses heuristic metro and bus legs, labelled as estimates.
