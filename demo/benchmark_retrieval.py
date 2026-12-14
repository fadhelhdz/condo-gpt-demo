"""Compare the previous demo FAISS lookup with local matching on synthetic queries."""

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing

from langchain_core.embeddings import DeterministicFakeEmbedding
from sqlalchemy.pool import StaticPool

from building_lookup import BuildingLookup
from demo import DEMO_SQL, building_lookup_sql
from main import connect_database
from tools import create_building_lookup_tool, create_faiss_retriever, legacy_lookup_text


# Rows 4-7 are benchmark-only. They add a shared street, a near-duplicate name,
# a missing alias and a duplicate alias without changing the demo's sales data.
EXTRA_BUILDINGS = (
    (4, "Example Tower West", "110 Example Avenue"),
    (5, "Harbor House", "210 Sample Street"),
    (6, None, "450 O'Neil Road"),
    (7, "Harbor House", "800 Harbor Lane"),
)
EXPECTED_ROWS = {
    1: (1, "Example Tower", "100 Example Avenue"),
    2: (2, "Sample Residences", "200 Sample Street"),
    3: None,  # Demo Lofts is unapproved.
    **{row[0]: row for row in EXTRA_BUILDINGS},
}

# None means a unique building should not be selected. The human intent behind
# "ET" is recorded here, even though the data has no expansion for that alias.
CASES = (
    ("alias", "Example Tower", 1),
    ("alias", " SAMPLE-residences ", 2),
    ("alias", "Demo Lofts", 3),
    ("alias", "example tower west", 4),
    ("alias", "Tower West", 4),
    ("alias", "Residences", 2),
    ("alias", "ET", 1),
    ("address", "100 Example Avenue", 1),
    ("address", "110 Example Ave.", 4),
    ("address", "100 Example", 1),
    ("address", "200 Sample", 2),
    ("address", "210 Sample St", 5),
    ("address", "300 Demo Dr", 3),
    ("address", "450 O'Neil Rd", 6),
    ("address", "800 Harbor", 7),
    ("typo", "Exampel Tower", 1),
    ("typo", "Sample Residnces", 2),
    ("typo", "Demo Lofst", 3),
    ("typo", "Example Twer West", 4),
    ("typo", "110 Exampel Ave", 4),
    ("typo", "800 Harbr Lane", 7),
    ("typo", "Smpl Rsdncs", 2),
    ("ambiguous", "Harbor House", None),
    ("ambiguous", "Example Avenue", None),
    ("ambiguous", "Sample St", None),
    ("ambiguous", "Example", None),
    ("ambiguous", "Tower", None),
    ("ambiguous", "Sample", None),
    ("unknown", "999 Example Ave", None),
    ("unknown", "Moonlight Plaza", None),
    ("unknown", "Sample Residences North", None),
    ("unknown", "", None),
)


def run_benchmark():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript(DEMO_SQL.read_text(encoding="utf-8"))
        with connection:
            connection.executemany(
                "INSERT INTO core_condobuilding (id, alt_name, address, market_id, approved) VALUES (?, ?, ?, 1, 1)",
                EXTRA_BUILDINGS,
            )
        db = connect_database("sqlite://", creator=lambda: connection, poolclass=StaticPool)
        return evaluate(db, connection)


def evaluate(db, connection):
    legacy_ids = defaultdict(set)
    for building_id, name, address in connection.execute("SELECT id, alt_name, address FROM core_condobuilding"):
        for value in (name, address):
            if value:
                legacy_ids[legacy_lookup_text(value)].add(building_id)

    faiss = create_faiss_retriever(db, DeterministicFakeEmbedding(size=64))
    lookup = BuildingLookup.from_database(db)
    tool = create_building_lookup_tool(lookup)
    totals = Counter()
    correct = Counter()
    outcomes = []
    for category, query, expected_id in CASES:
        document = faiss.invoke(query)[0]
        candidates = {
            "FAISS": sorted(legacy_ids[document.page_content]),
            "Exact": [building.id for building in lookup.match(query, fuzzy=False)],
            "Fuzzy": [match["id"] for match in json.loads(tool.invoke({"query": query}))],
        }
        totals[category] += 1
        for method, ids in candidates.items():
            selected = ids[0] if len(ids) == 1 else None
            if expected_id is None:
                correct[method, category, "lookup"] += selected is None
                continue
            hit = selected == expected_id
            row = None
            if selected is not None:
                row = connection.execute(building_lookup_sql([selected])).fetchone()
            correct[method, category, "lookup"] += hit
            correct[method, category, "sqlite"] += hit and row == EXPECTED_ROWS[expected_id]
        outcomes.append((category, query, expected_id, candidates))
    return totals, correct, outcomes


def main():
    totals, correct, outcomes = run_benchmark()
    methods = ("FAISS", "Exact", "Fuzzy")
    resolvable = ("alias", "address", "typo")
    print("Category                FAISS       Exact       Fuzzy")
    print("                        (top-1 / SQLite result correct)")
    for category in totals:
        if category not in resolvable:
            continue
        scores = "   ".join(
            f"{correct[method, category, 'lookup']}/{correct[method, category, 'sqlite']} of {totals[category]}"
            for method in methods
        )
        print(f"{category:19} {scores}")
    count = sum(totals[category] for category in resolvable)
    for method in methods:
        top1 = sum(correct[method, category, "lookup"] for category in resolvable)
        sqlite = sum(correct[method, category, "sqlite"] for category in resolvable)
        print(f"{method:5} top-1 {top1}/{count} ({top1 / count:.1%}), SQLite {sqlite}/{count}")
    print("\nNon-selection (FAISS, exact, fuzzy):")
    for category in ("ambiguous", "unknown"):
        scores = ", ".join(f"{correct[method, category, 'lookup']}/{totals[category]}" for method in methods)
        print(f"{category:11} {scores}")
    print("\nPer-query expected ID and candidate IDs (FAISS, exact, fuzzy):")
    for category, query, expected_id, candidates in outcomes:
        print(f"{category:11} {query!r:26} {str(expected_id):4} {list(candidates.values())}")


if __name__ == "__main__":
    main()
