"""
IMDb non-commercial datasets (https://datasets.imdbws.com), personal and
non-commercial use. Helpers to read the files we use.
"""

from __future__ import annotations

import gzip

TV_TYPES = {"tvSeries", "tvMiniSeries"}


def most_voted_series(
    basics_path: str, ratings_path: str, min_votes: int = 2000
) -> list[tuple[str, str, int, str]]:
    """IMDb TV series and mini-series, most votes first: (imdb_id, title, votes, start year).

    Adult titles are left out.
    """
    votes = {}
    with gzip.open(ratings_path, "rt", encoding="utf-8") as f:
        next(f)
        for line in f:
            t, _, v = line.rstrip("\n").split("\t")
            if int(v) >= min_votes:
                votes[t] = int(v)
    out = []
    with gzip.open(basics_path, "rt", encoding="utf-8") as f:
        next(f)
        for line in f:
            p = line.rstrip("\n").split("\t")
            if p[0] in votes and p[1] in TV_TYPES and p[4] == "0":
                out.append((p[0], p[2], votes[p[0]], p[5]))
    return sorted(out, key=lambda r: -r[2])
