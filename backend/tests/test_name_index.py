"""Fuzzy place-name matching: unfinished words, typos, other names, ranking."""
from app.name_index import Entry, NameIndex

ROWS = [
    ("Millennium City Centre Gurugram", "Millennium City Centre Gurugram", 0.5, "osm"),
    ("HUDA City Centre", "Millennium City Centre Gurugram", 0.5, "osm"),
    ("Millenium Ground", "Millenium Ground", 0.38, "osm"),
    ("Huda City Centre", "Huda City Centre", 1.0, "metro"),
    ("Vipul Tech Square", "Vipul Tech Square", 0.38, "osm"),
    ("Vipul World", "Vipul World", 0.47, "osm"),
    ("Rajiv Chowk", "Rajiv Chowk", 1.0, "metro"),
    ("DLF Galleria", "DLF Galleria", 0.3, "osm"),
]
INDEX = NameIndex([Entry(a, c, w, k, 28.4 if k == "metro" else None, 77.0 if k == "metro" else None)
                   for a, c, w, k in ROWS])


def names(q):
    return [m.entry.canonical for m in INDEX.match(q)]


def test_unfinished_word_prefers_better_known_place():
    assert names("mille")[:2] == ["Millennium City Centre Gurugram", "Millenium Ground"]


def test_missing_word_and_typos():
    assert names("vipul square") == ["Vipul Tech Square"]
    assert names("rajiv chok") == ["Rajiv Chowk"]
    assert names("dlf galeria") == ["DLF Galleria"]
    assert names("huda city center")[0] == "Huda City Centre"


def test_old_name_finds_current_name_and_station_comes_first():
    found = INDEX.match("huda city")
    assert [(m.entry.canonical, m.entry.kind) for m in found] == [
        ("Huda City Centre", "metro"), ("Millennium City Centre Gurugram", "osm")]
    assert found[1].entry.alias == "HUDA City Centre"


def test_every_word_must_match_and_short_words_are_not_typos():
    assert names("vipul xyzzy") == []
    assert names("dl") == ["DLF Galleria"]     # a prefix, not a typo of something else
