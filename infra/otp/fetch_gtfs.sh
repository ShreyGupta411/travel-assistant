#!/usr/bin/env bash
# Downloads Delhi GTFS feeds from the Mobility Database mirror (no portal sign-in needed) into
# infra/otp/data/ under the names build-config.json expects.
#
# Source and licence: Delhi Transport Stack (https://delhi.transportstack.in), LicenceAgreement1.0.
# The licence requires attribution to Transport Stack in the app, allows derivatives (the OTP graph),
# forbids redistributing the raw feeds on their own, and requires modified copies to say what changed.
# Its permitted recipients are registered users: register an account before production use.
#
# Usage: ./fetch_gtfs.sh   (check the Mobility Database pages for newer dataset ids first)
set -euo pipefail
cd "$(dirname "$0")/data"

# Mobility Database feed ids: mdb-3668 Delhi Metro (DMRC), mdb-3666 Delhi Buses (DTC + DIMTS cluster).
DMRC_URL="https://files.mobilitydatabase.org/mdb-3668/mdb-3668-202611231654/mdb-3668-202611231654.zip"
DTC_URL="https://files.mobilitydatabase.org/mdb-3666/mdb-3666-202611231654/mdb-3666-202611231654.zip"
# The DMRC calendar ends 2025-12-31 in the published feed; we extend it so OTP has service today.
DMRC_EXTEND_TO="20271231"

tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

fetch() {  # url, output name: drops macOS metadata so OTP sees only GTFS files
  curl -fsSL -o "$tmp/$2.src.zip" "$1"
  mkdir -p "$tmp/$2" && unzip -q -o "$tmp/$2.src.zip" -d "$tmp/$2" -x '__MACOSX/*'
}

fetch "$DMRC_URL" dmrc
fetch "$DTC_URL" dtc

# Modified copy (licence, Schedule 1 item 8): record the change in feed_info.txt and a CHANGES file.
orig_end="$(awk -F, 'NR==2{print $NF}' "$tmp/dmrc/calendar.txt")"
awk -F, -v OFS=, -v end="$DMRC_EXTEND_TO" 'NR==1{print; next}{$NF=end; print}' \
  "$tmp/dmrc/calendar.txt" > "$tmp/cal" && mv "$tmp/cal" "$tmp/dmrc/calendar.txt"
printf 'feed_publisher_name,feed_publisher_url,feed_lang,feed_version\n%s,%s,en,%s\n' \
  "Delhi Transport Stack (DMRC) - modified" "https://delhi.transportstack.in" \
  "dmrc_static_gtfs_v1+calendar-extended-to-$DMRC_EXTEND_TO" > "$tmp/dmrc/feed_info.txt"
printf 'Modified from dmrc_static_gtfs_v1 (Delhi Transport Stack).\ncalendar.txt end_date changed from %s to %s; timetables unchanged.\n' \
  "$orig_end" "$DMRC_EXTEND_TO" > "$tmp/dmrc/CHANGES.txt"

for f in dmrc dtc; do
  (cd "$tmp/$f" && rm -f "../$f-gtfs.zip" && zip -q -r "../$f-gtfs.zip" .)
  mv "$tmp/$f-gtfs.zip" "./$f-gtfs.zip"
done
echo "$(date -u +%Y-%m-%d) dmrc=$DMRC_URL dtc=$DTC_URL" > gtfs.as_of
ls -l dmrc-gtfs.zip dtc-gtfs.zip
echo "next: rebuild the OTP graph and the search name list; infra/otp/refresh.sh does all of it"
