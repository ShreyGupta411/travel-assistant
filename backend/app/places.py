"""Place search for the trip form, in this order: saved places, metro stations, places from a
self-hosted Nominatim geocoder (on the same Delhi NCR OpenStreetMap extract the routers use), then
bus stops.

Nominatim needs whole, correctly spelt words, so typed text first goes through a fuzzy name index
(app/name_index.py: "mille" -> "Millennium City Centre Gurugram", "vipul square" -> "Vipul Tech
Square"); the names it suggests are then looked up in Nominatim for address and coordinates.
Metro stations come straight from the index; bus stops (and stations, if there is no index) from
OpenTripPlanner's GTFS stop search. Every source is optional: when one is unset or down, the
others answer."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx

from app import name_index
from app.config import settings

# Delhi NCR, as clipped in infra/osm/fetch.sh: lon_min, lat_max, lon_max, lat_min (Nominatim order).
NCR_VIEWBOX = "76.80,28.95,77.65,28.25"
TIMEOUT_S = 2.0
MAX_RESULTS = 8
MAX_STATIONS = 3
MAX_BUS_STOPS = 2
MAX_SUGGESTIONS = 6        # names from the fuzzy index looked up per search
HITS_PER_SUGGESTION = 2    # the same name in two areas (two "DLF Galleria"s) both show
# Spellings people type that OpenStreetMap writes differently; tried when the first search is empty.
SPELLINGS = [(r"\bcenter\b", "centre"), (r"\bsec\b\.?", "sector"), (r"\bhosp\b\.?", "hospital")]

# Sample Delhi places for testing (approximate coordinates). Real saved places (Home, Office)
# come with the user database layer.
SAVED = [
    {"name": "Connaught Place", "lat": 28.6315, "lng": 77.2167},
    {"name": "IGI Airport T3", "lat": 28.5562, "lng": 77.1000},
    {"name": "Dwarka Sector 21", "lat": 28.5523, "lng": 77.0583},
    {"name": "Noida Sector 18", "lat": 28.5708, "lng": 77.3261},
    {"name": "Cyber City, Gurugram", "lat": 28.4950, "lng": 77.0890},
    {"name": "Hauz Khas", "lat": 28.5494, "lng": 77.2001},
    {"name": "Karol Bagh", "lat": 28.6519, "lng": 77.1909},
    {"name": "Nehru Place", "lat": 28.5491, "lng": 77.2533},
]


def _saved_matches(q: str) -> list[dict[str, Any]]:
    words = q.lower().split()
    return [{**p, "detail": "Saved place", "source": "saved"} for p in SAVED
            if all(w in p["name"].lower() for w in words)]


AREA_KEYS = ("suburb", "neighbourhood", "quarter", "city_district", "village", "hamlet")
CITY_KEYS = ("city", "town", "county", "state_district")


def _short(hit: dict[str, Any]) -> tuple[str, str]:
    """Nominatim's display_name is long ("Rajiv Chowk, Connaught Place, Chanakya Puri Tehsil, New
    Delhi, Delhi, 110001, India"). Keep the place name, and "area, city" as the detail line."""
    parts = [p.strip() for p in hit.get("display_name", "").split(",") if p.strip()]
    name = hit.get("name") or (parts[0] if parts else "")
    addr = hit.get("address") or {}
    area = next((addr[k] for k in AREA_KEYS if addr.get(k) and addr[k] != name), "")
    city = next((addr[k] for k in CITY_KEYS if addr.get(k) and addr[k] not in (name, area)), "")
    return name, ", ".join(x for x in (area, city) if x)


def _geocode(q: str, limit: int = MAX_RESULTS) -> list[dict[str, Any]]:
    r = httpx.get(f"{settings.geocoder_url}/search", timeout=TIMEOUT_S, params={
        "q": q, "format": "jsonv2", "limit": limit, "countrycodes": "in",
        "viewbox": NCR_VIEWBOX, "bounded": 1, "accept-language": "en", "dedupe": 1,
        "addressdetails": 1, "namedetails": 1,
    })
    r.raise_for_status()
    words = q.lower().split()
    out = []
    for hit in r.json():
        name, detail = _short(hit)
        if not name:
            continue
        # A renamed place matched by its old name ("HUDA City Centre" is now "Millennium City
        # Centre Gurugram"): say so, or the result looks unrelated to what was typed.
        old = (hit.get("namedetails") or {}).get("old_name", "")
        if old and all(w in old.lower() for w in words) and not all(w in name.lower() for w in words):
            detail = f"Formerly {old}" + (f" · {detail}" if detail else "")
        out.append({"name": name, "detail": detail, "lat": float(hit["lat"]), "lng": float(hit["lon"]),
                    "source": "osm"})
    return out


def _respelled(q: str) -> str:
    out = q.lower()
    for pattern, repl in SPELLINGS:
        out = re.sub(pattern, repl, out)
    return out


STOPS_QUERY = "query($n: String!) { stops(name: $n) { name vehicleMode lat lon } }"


def _transit_stops(q: str) -> list[dict[str, Any]]:
    """Metro stations first, then a few bus stops, from the GTFS feeds loaded in OpenTripPlanner."""
    r = httpx.post(f"{settings.otp_url}/otp/gtfs/v1", timeout=TIMEOUT_S,
                   json={"query": STOPS_QUERY, "variables": {"n": q}})
    r.raise_for_status()
    stops = r.json()["data"]["stops"] or []
    metro = [s for s in stops if s["vehicleMode"] in ("SUBWAY", "RAIL", "TRAM")]
    bus = [s for s in stops if s["vehicleMode"] == "BUS"]
    # Shortest names first: "AIIMS" before "AIIMS Eye Center Trilok Puri".
    metro.sort(key=lambda s: len(s["name"]))
    bus.sort(key=lambda s: len(s["name"]))
    return ([{"name": s["name"], "detail": "Metro station", "lat": s["lat"], "lng": s["lon"], "source": "gtfs"}
             for s in metro[:MAX_STATIONS]] +
            [{"name": s["name"], "detail": "Bus stop", "lat": s["lat"], "lng": s["lon"], "source": "gtfs"}
             for s in bus[:MAX_BUS_STOPS]])


def _suggested(matches: list[name_index.Match]) -> tuple[list[dict[str, Any]], list[name_index.Match]]:
    """Metro stations from the index as results, and the map names still to look up."""
    stations, to_look_up = [], []
    for m in matches:
        e = m.entry
        if e.kind == "metro" and e.lat is not None and e.lng is not None:
            stations.append({"name": e.canonical, "detail": "Metro station", "lat": e.lat, "lng": e.lng,
                             "source": "gtfs"})
        elif e.kind == "osm":
            to_look_up.append(m)
    return stations, to_look_up


def _look_up(m: name_index.Match) -> list[dict[str, Any]]:
    """Nominatim hits for a suggested name: those with exactly that name, else the first one."""
    hits = _geocode(m.entry.canonical, limit=4)
    exact = [h for h in hits if h["name"].lower() == m.entry.canonical.lower()] or hits[:1]
    if m.entry.alias.lower() != m.entry.canonical.lower():
        # Matched an old or alternative name ("HUDA City Centre"): say so, or the result looks
        # unrelated to what was typed.
        for h in exact:
            if not h["detail"].startswith("Formerly"):
                h["detail"] = f"Also called {m.entry.alias}" + (f" · {h['detail']}" if h["detail"] else "")
    return exact[:HITS_PER_SUGGESTION]


def search(q: str) -> list[dict[str, Any]]:
    q = q.strip()
    if len(q) < 2:
        return []
    results = _saved_matches(q)

    index = name_index.load(settings.place_names_path) if settings.place_names_path else None
    matches = index.match(q, MAX_SUGGESTIONS) if index else []
    stations, to_look_up = _suggested(matches)
    if not settings.geocoder_url:
        to_look_up = []

    def otp_stops() -> list[dict[str, Any]]:
        if not settings.otp_url:
            return []
        try:
            stops = _transit_stops(q)
            if not stops and _respelled(q) != q.lower():
                stops = _transit_stops(_respelled(q))
            return stops
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            return []   # the other sources still answer

    def typed_as_is() -> list[dict[str, Any]]:
        if not settings.geocoder_url:
            return []
        found = _geocode(q)
        if not found and _respelled(q) != q.lower():
            found = _geocode(_respelled(q))
        return found

    def safe(fn, *args) -> list[dict[str, Any]]:
        try:
            return fn(*args)
        except (httpx.HTTPError, KeyError, ValueError):
            return []

    # All lookups at once: each is a local call of 10-50 ms.
    with ThreadPoolExecutor(max_workers=2 + len(to_look_up)) as pool:
        stops_f = pool.submit(otp_stops)
        typed_f = pool.submit(safe, typed_as_is)
        suggested_f = [pool.submit(safe, _look_up, m) for m in to_look_up]
        stops = stops_f.result()
        suggested = [h for f in suggested_f for h in f.result()]
        typed = typed_f.result()

    results += stations + [p for p in stops if p["detail"] == "Metro station"]
    results += suggested + typed
    results += [p for p in stops if p["detail"] == "Bus stop"]
    seen, unique = set(), []
    for p in results:  # same name in the same area counts once (station, its exits, a bus stop)
        key = (p["name"].lower(), p["detail"].split(" · ")[-1].lower())
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique[:MAX_RESULTS]
