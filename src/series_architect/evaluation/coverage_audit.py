"""
Read-only: how many of IMDb's best-known series are missing from the catalog.

"Best known" = IMDb TV series and mini-series by number of votes
(IMDb non-commercial datasets title.basics + title.ratings).

Run: python -m series_architect.evaluation.coverage_audit basics.tsv.gz ratings.tsv.gz
"""

from __future__ import annotations

import sys

from series_architect.db import fetch_all
from series_architect.etl.imdb import most_voted_series

CUTOFFS = (100, 250, 500, 1000, 2000)


def main() -> None:
    basics, ratings = sys.argv[1], sys.argv[2]
    ranked = most_voted_series(basics, ratings)
    have = {r[0] for r in fetch_all("SELECT imdb_id FROM series WHERE imdb_id IS NOT NULL")}
    print("=== COVERAGE ===")
    print("| IMDb most-voted series | In catalog | Missing |\n| --- | --- | --- |")
    for n in CUTOFFS:
        top = ranked[:n]
        inside = sum(r[0] in have for r in top)
        print(f"| Top {n} | {inside} ({inside / n:.0%}) | {n - inside} |")
    missing = [r for r in ranked[:500] if r[0] not in have]
    print("\nMissing from the top 500 (first 60):\n")
    print("; ".join(f"{t} ({y}, {v:,} votes)" for _, t, v, y in missing[:60]))
    rank = {r[0]: i + 1 for i, r in enumerate(ranked)}
    mr = [r for r in ranked if r[1] == "Mr. Robot"]
    for r in mr:
        print(f"\nMr. Robot: rank {rank[r[0]]} by IMDb votes, {r[2]:,} votes, in catalog: {r[0] in have}")
    print("=== END COVERAGE ===")


if __name__ == "__main__":
    main()
