"""Place search: saved places first, Nominatim results shortened and limited to NCR, and a safe
fallback to saved places when the geocoder is down."""
import dataclasses

import httpx
from fastapi.testclient import TestClient

from app import places
from app.main import app

client = TestClient(app)

RAJIV = {"name": "Rajiv Chowk", "lat": "28.6328", "lon": "77.2197",
         "address": {"suburb": "Connaught Place", "city": "New Delhi", "state": "Delhi"},
         "display_name": "Rajiv Chowk, Connaught Place, Chanakya Puri Tehsil, New Delhi, Delhi, 110001, India"}
NOIDA_MALL = {"name": "", "lat": "28.5675", "lon": "77.3211",
              "display_name": "DLF Mall of India, Sector 18, Noida, Gautam Buddha Nagar, Uttar Pradesh, India",
              "address": {"suburb": "Nithari", "city": "Noida", "state_district": "Gautam Buddha Nagar"}}


def _geocoder(monkeypatch, handler):
    monkeypatch.setattr(places, "settings", dataclasses.replace(places.settings, geocoder_url="http://geo"))
    monkeypatch.setattr(places.httpx, "get", handler)


def test_saved_places_first_then_osm(monkeypatch):
    seen = {}

    def fake_get(url, params=None, timeout=None):
        seen.update(params)
        return httpx.Response(200, json=[RAJIV, NOIDA_MALL], request=httpx.Request("GET", url))

    _geocoder(monkeypatch, fake_get)
    r = client.get("/v1/places/search", params={"q": "noida"})
    assert r.status_code == 200
    names = [p["name"] for p in r.json()]
    assert names[0] == "Noida Sector 18"                      # saved place match comes first
    assert "Rajiv Chowk" in names and "DLF Mall of India" in names
    rajiv = next(p for p in r.json() if p["name"] == "Rajiv Chowk")
    assert rajiv["detail"] == "Connaught Place, New Delhi" and rajiv["source"] == "osm"
    mall = next(p for p in r.json() if p["name"] == "DLF Mall of India")
    assert mall["detail"] == "Nithari, Noida"
    assert seen["bounded"] == 1 and seen["viewbox"] == places.NCR_VIEWBOX


def test_geocoder_down_still_returns_saved(monkeypatch):
    def down(*a, **k):
        raise httpx.ConnectError("refused")

    _geocoder(monkeypatch, down)
    r = client.get("/v1/places/search", params={"q": "hauz"})
    assert [p["name"] for p in r.json()] == ["Hauz Khas"]


def test_query_too_short_is_rejected():
    assert client.get("/v1/places/search", params={"q": "a"}).status_code == 422


def test_metro_station_first_and_renamed_place_labelled(monkeypatch):
    renamed = {"name": "Millennium City Centre Gurugram", "lat": "28.459", "lon": "77.072",
               "display_name": "Millennium City Centre Gurugram, IFFCO Chowk, Gurgaon, India",
               "address": {"suburb": "IFFCO Chowk", "city": "Gurgaon"},
               "namedetails": {"name": "Millennium City Centre Gurugram", "old_name": "HUDA City Centre"}}
    geo_queries = []

    def fake_get(url, params=None, timeout=None):
        geo_queries.append(params["q"])
        hits = [renamed] if "centre" in params["q"] else []   # OSM spells it "Centre"
        return httpx.Response(200, json=hits, request=httpx.Request("GET", url))

    def fake_post(url, json=None, timeout=None):
        stops = [{"name": "Huda City Centre", "vehicleMode": "SUBWAY", "lat": 28.459, "lon": 77.072},
                 {"name": "Huda City Centre Gate 2", "vehicleMode": "BUS", "lat": 28.46, "lon": 77.07}]
        hit = "centre" in json["variables"]["n"]
        return httpx.Response(200, json={"data": {"stops": stops if hit else []}},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(places, "settings", dataclasses.replace(
        places.settings, geocoder_url="http://geo", otp_url="http://otp"))
    monkeypatch.setattr(places.httpx, "get", fake_get)
    monkeypatch.setattr(places.httpx, "post", fake_post)
    r = client.get("/v1/places/search", params={"q": "huda city center"}).json()
    assert [p["detail"] for p in r] == [
        "Metro station", "Formerly HUDA City Centre · IFFCO Chowk, Gurgaon", "Bus stop"]
    assert geo_queries == ["huda city center", "huda city centre"]


def test_fuzzy_suggestions_are_looked_up_by_their_full_name(monkeypatch, tmp_path):
    names = tmp_path / "names.tsv"
    names.write_text("Vipul Tech Square\tVipul Tech Square\t0.38\tosm\t\t\n"
                     "Huda City Centre\tHuda City Centre\t1\tmetro\t28.4591\t77.0726\n")
    asked = []

    def fake_get(url, params=None, timeout=None):
        asked.append(params["q"])
        hits = []
        if params["q"] == "Vipul Tech Square":
            hits = [{"name": "Vipul Tech Square", "lat": "28.4579", "lon": "77.0717",
                     "display_name": "Vipul Tech Square, Sector 43, Gurgaon, India",
                     "address": {"suburb": "Sector 43", "city": "Gurgaon"}}]
        return httpx.Response(200, json=hits, request=httpx.Request("GET", url))

    monkeypatch.setattr(places, "settings", dataclasses.replace(
        places.settings, geocoder_url="http://geo", otp_url="", place_names_path=str(names)))
    monkeypatch.setattr(places.httpx, "get", fake_get)
    r = client.get("/v1/places/search", params={"q": "vipul square"}).json()
    assert [(p["name"], p["detail"]) for p in r] == [("Vipul Tech Square", "Sector 43, Gurgaon")]
    assert sorted(asked) == ["Vipul Tech Square", "vipul square"]   # suggestion and the text as typed
    r = client.get("/v1/places/search", params={"q": "huda cit"}).json()
    assert r[0] == {"name": "Huda City Centre", "detail": "Metro station", "lat": 28.4591, "lng": 77.0726,
                    "source": "gtfs"}
