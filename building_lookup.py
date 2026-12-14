"""Deterministic building lookup for the offline demo."""

import ast
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher


_STREET_TYPES = {
    "ave": "avenue", "st": "street", "dr": "drive", "ln": "lane", "ct": "court",
    "rd": "road", "blvd": "boulevard",
}
MIN_SIMILARITY = 0.78
AMBIGUITY_MARGIN = 0.05


@dataclass(frozen=True)
class Building:
    id: int
    name: str | None
    address: str


def _normalize(text, *, address=False):
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())
    if address and words:
        words[-1] = _STREET_TYPES.get(words[-1], words[-1])
    return " ".join(words)


def _score(query, value, fuzzy):
    if not query:
        return 0
    if query == value:
        return 3
    if not fuzzy:
        return 0

    words = query.split()
    tokens = value.split()
    # A conflicting house number (or a number in a building name) is not a typo.
    if any(word.isdecimal() and word not in tokens for word in words):
        return 0
    if all(word.isdecimal() or len(word) >= 3 for word in words) and any(
        tokens[start:start + len(words)] == words for start in range(len(tokens))
    ):
        return 2
    if len(query) < 4:
        return 0
    return SequenceMatcher(None, query, value, autojunk=False).ratio()


class BuildingLookup:
    def __init__(self, buildings):
        self.entries = [
            (building, _normalize(building.name or ""), _normalize(building.address, address=True))
            for building in buildings
        ]

    @classmethod
    def from_database(cls, db):
        rows = db.run("SELECT id, alt_name, address FROM core_condobuilding ORDER BY id")
        return cls(Building(*row) for row in ast.literal_eval(rows or "[]"))

    def match(self, query, *, fuzzy=True):
        """Return zero matches, one selected building, or several tied candidates."""
        name_query = _normalize(query)
        address_query = _normalize(query, address=True)
        scored = []
        for building, name, address in self.entries:
            score = max(_score(name_query, name, fuzzy), _score(address_query, address, fuzzy))
            if score >= MIN_SIMILARITY:
                scored.append((score, building))
        scored.sort(key=lambda item: (-item[0], item[1].id))
        if not scored:
            return []
        best = scored[0][0]
        return [building for score, building in scored if best - score <= AMBIGUITY_MARGIN]
