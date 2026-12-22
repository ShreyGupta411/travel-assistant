"""Typo- and prefix-tolerant matching of search text against known place names.

Nominatim only finds whole, correctly spelt words, so "mille" or "vipul square" find nothing.
This index turns what the user typed into the names it most likely means ("Millennium City Centre
Gurugram", "Vipul Tech Square"); the caller then looks those names up for addresses and
coordinates. The name list comes from infra/geocoder/export_names.sh (OSM names, old and
alternative names, metro station names with coordinates).

Every typed word must match a word of the name, by one of:
  exact word (100), start of a word (95: "mille" -> "millennium"),
  a typo of a word (ratio x 0.9: "chowck" -> "chowk"), or a typo of a word's start (ratio x 0.85).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

from rapidfuzz import fuzz, process

MIN_TYPO_LEN = 4          # shorter words match exactly or as a prefix only: "dl" is not a typo of "dlf"
TYPO_CUTOFF = 80          # rapidfuzz ratio below this is not a typo, just a different word
PREFIX_SCORE = 95
MAX_TOKEN_MATCHES = 40    # typo candidates considered per typed word


@dataclass(frozen=True)
class Entry:
    alias: str            # the name that matched (may be an old or alternative name)
    canonical: str        # the place's current name
    weight: float         # importance from the map data; metro stations get 1
    kind: str             # "osm" or "metro"
    lat: Optional[float]
    lng: Optional[float]


@dataclass(frozen=True)
class Match:
    entry: Entry
    score: float


def words(text: str) -> list[str]:
    return re.sub(r"[^0-9a-z]+", " ", text.lower()).split()


class NameIndex:
    def __init__(self, entries: list[Entry]):
        self.entries = entries
        self.tokens: list[list[str]] = [words(e.alias) for e in entries]
        postings: dict[str, set[int]] = {}
        for i, toks in enumerate(self.tokens):
            for t in toks:
                postings.setdefault(t, set()).add(i)
        self.postings = postings
        self.vocab = sorted(postings)
        self._starts: dict[int, list[str]] = {}

    @classmethod
    def load(cls, path: str | Path) -> "NameIndex":
        entries = []
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            cols = line.split("\t")
            if len(cols) < 6 or not cols[0].strip():
                continue
            alias, canonical, weight, kind, lat, lng = cols[:6]
            entries.append(Entry(alias.strip(), canonical.strip(), float(weight or 0), kind,
                                 float(lat) if lat else None, float(lng) if lng else None))
        return cls(entries)

    def _word_starts(self, n: int) -> list[str]:
        if n not in self._starts:
            self._starts[n] = [t[:n] for t in self.vocab]
        return self._starts[n]

    def _token_scores(self, typed: str) -> dict[str, float]:
        """Vocabulary words this typed word may mean, with a score out of 100."""
        found: dict[str, float] = {}

        def keep(word: str, score: float) -> None:
            if score > found.get(word, 0):
                found[word] = score

        if typed in self.postings:
            keep(typed, 100)
        for word in self.vocab:            # sorted list: a linear scan is still ~1 ms for 30k words
            if word.startswith(typed) and word != typed:
                keep(word, PREFIX_SCORE)
        if len(typed) >= MIN_TYPO_LEN:
            for word, score, _ in process.extract(typed, self.vocab, scorer=fuzz.ratio,
                                                  score_cutoff=TYPO_CUTOFF, limit=MAX_TOKEN_MATCHES):
                keep(word, score * 0.9)
            starts = self._word_starts(len(typed))
            for _, score, i in process.extract(typed, starts, scorer=fuzz.ratio,
                                               score_cutoff=TYPO_CUTOFF, limit=MAX_TOKEN_MATCHES):
                if len(self.vocab[i]) > len(typed):
                    keep(self.vocab[i], score * 0.85)
        return found

    def match(self, text: str, limit: int = 5) -> list[Match]:
        """Best names for the typed text, one per place name (current name and kind)."""
        typed = words(text)
        if not typed:
            return []
        per_word: list[dict[int, float]] = []
        for t in typed:
            entry_scores: dict[int, float] = {}
            for word, score in self._token_scores(t).items():
                for i in self.postings[word]:
                    if score > entry_scores.get(i, 0):
                        entry_scores[i] = score
            if not entry_scores:
                return []
            per_word.append(entry_scores)
        common = set.intersection(*(set(s) for s in per_word))
        ranked = sorted(
            common,
            key=lambda i: (-round(sum(s[i] for s in per_word) / len(per_word)),   # how well it matches
                           self.entries[i].kind != "metro",                      # stations first
                           -self.entries[i].weight,                              # better-known places
                           len(self.tokens[i]) - len(typed)))                    # fewer extra words
        out: list[Match] = []
        seen: set[tuple[str, str]] = set()
        for i in ranked:
            e = self.entries[i]
            key = (e.canonical.lower(), e.kind)
            if key in seen:
                continue
            seen.add(key)
            out.append(Match(e, sum(s[i] for s in per_word) / len(per_word)))
            if len(out) == limit:
                break
        return out


@lru_cache(maxsize=4)
def load(path: str) -> Optional[NameIndex]:
    """The index for a path, loaded once; None when the file is missing (search still works,
    without typo and prefix matching)."""
    try:
        return NameIndex.load(path)
    except OSError:
        return None
