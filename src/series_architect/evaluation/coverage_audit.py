"""
Read-only: how many of IMDb's best-known series are missing from the catalog.

"Best known" = IMDb TV series and mini-series by number of votes
(IMDb non-commercial datasets title.basics + title.ratings).

Run: python -m series_architect.evaluation.coverage_audit basics.tsv.gz ratings.tsv.gz
"""

from __future__ import annotations

import gzip
import sys

from series_architect.db import fetch_all

TV_TYPES = {"tvSeries", "tvMiniSeries"}
CUTOFFS = (100, 250, 500, 1000, 2000)


def most_voted_series(basics_path: str, ratings_path: str) -> list[tuple[str, str, int, str]]:
    votes = {}
    with gzip.open(ratings_path, "rt", encoding="utf-8") as f:
        next(f)
        for line in f:
            t, _, v = line.rstrip("\n").split("\t")
            if int(v) >= 2000:
                votes[t] = int(v)
    out = []
    with gzip.open(basics_path, "rt", encoding="utf-8") as f:
        next(f)
        for line in f:
            p = line.rstrip("\n").split("\t")
            if p[0] in votes and p[1] in TV_TYPES:
                out.append((p[0], p[2], votes[p[0]], p[5]))
    return sorted(out, key=lambda r: -r[2])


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
