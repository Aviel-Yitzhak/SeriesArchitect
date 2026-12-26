"""
Why does a profile get its picks? Per-feature breakdown for one showcase profile.

For the profile's top picks and for a list of shows we would expect, prints
the rank, the score and each feature's contribution (weight x average
similarity to the likes). Read-only.

Run: python -m series_architect.evaluation.diagnose "Aviel's 19 (2026-12-26)"
"""

from __future__ import annotations

import sys

from series_architect.evaluation.offline import (
    SimilarityCache,
    _title,
    load_catalog,
    load_showcase,
    rank,
)
from series_architect.recommender import features
from series_architect.recommender.constants import FEATURE_WEIGHTS
from series_architect.recommender.features import preload_series_data

EXPECTED = [
    "Mad Men", "Ozark", "Peaky Blinders", "True Detective", "Westworld", "Stranger Things",
    "House of Cards", "Boardwalk Empire", "Chernobyl", "Sherlock", "The Crown", "Yellowstone",
    "Parks and Recreation", "Brooklyn Nine-Nine", "Ted Lasso", "The Last of Us", "Fleabag",
    "Barry", "Billions", "Suits", "House", "Mindhunter", "Mr. Robot", "The Leftovers",
    "Six Feet Under", "Friends", "Modern Family", "Narcos", "The Walking Dead", "Vikings",
]  # fmt: skip

FEATURES = {
    "genres": features.calculate_genres_similarity,
    "subgenres": features.calculate_subgenres_similarity,
    "keywords": features.calculate_keywords_similarity,
    "embedding": features.calculate_embedding_similarity,
    "year_proximity": features.calculate_year_proximity,
    "origin_country": features.calculate_origin_country_similarity,
    "popularity": features.calculate_popularity_similarity,
    "content_rating": features.calculate_content_rating_similarity,
    "number_of_seasons": features.calculate_seasons_similarity,
}
SHORT = ["genres", "subgenres", "keywords", "embedding", "year", "country", "pop", "rating", "seasons"]


def breakdown(candidate: int, likes: list[int]) -> list[float]:
    out = []
    for name, fn in FEATURES.items():
        avg = sum(fn(candidate, like) for like in likes) / len(likes)
        out.append(FEATURE_WEIGHTS.get(name, 0) * avg)
    return out


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else "Aviel's 19 (2026-12-26)"
    catalog = load_catalog()
    preload_series_data(catalog)
    likes = load_showcase(catalog)[name]
    sim = SimilarityCache()
    ranked = rank(likes, catalog, sim, "blend50")
    position = {c: i + 1 for i, (c, _) in enumerate(ranked)}
    score = dict(ranked)
    by_title = {(_title(c) or "").lower(): c for c in catalog}

    def row(c):
        parts = breakdown(c, likes)
        return (
            f"| {position.get(c, '-')} | {_title(c)} | {score.get(c, 0):.3f} | "
            + " | ".join(f"{p:.3f}" for p in parts)
            + f" | {sum(parts[4:]):.3f} |"
        )

    head = "| Rank | Series | Score | " + " | ".join(SHORT) + " | non-content |"
    sep = "|" + " --- |" * (len(SHORT) + 4)
    print("=== DIAGNOSE ===")
    print(f"### {name}: {len(likes)} likes\n\nTop 15\n\n{head}\n{sep}")
    for c, _ in ranked[:15]:
        print(row(c))
    print(f"\nShows we would expect\n\n{head}\n{sep}")
    for t in EXPECTED:
        c = by_title.get(t.lower())
        if c is not None and c not in likes:
            print(row(c))
    missing = [t for t in EXPECTED if t.lower() not in by_title]
    print(f"\nNot in the evaluated catalog: {', '.join(missing) or 'none'}")
    print("=== END DIAGNOSE ===")


if __name__ == "__main__":
    main()
