# OpenTripPlanner data

Put these files in `infra/otp/data/` before starting the `transit` profile:

- `delhi.osm.pbf`: the same Delhi NCR extract used for OSRM
- GTFS zip files for Delhi Metro and Delhi buses (check that they are current and that their licence allows commercial use)

Build the graph once (needs ~6 GB for Docker; stop other services first):

    docker run --rm -e JAVA_TOOL_OPTIONS=-Xmx6g -v "$PWD/infra/otp/data:/var/opentripplanner" opentripplanner/opentripplanner:latest --build --save

Then serve it with `docker compose --profile transit up -d` (uses a 4 GB heap).
Until OTP is running, the backend uses heuristic metro and bus legs, labelled as estimates.
