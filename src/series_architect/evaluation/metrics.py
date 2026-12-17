"""
Pure ranking metrics for the offline evaluation. No database access here,
so everything in this module is unit-testable.

``ranked`` is always the engine's full ranking (best first) of tmdb_ids.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from itertools import combinations
from math import log2


def rank_of(ranked: Sequence[int], item: int) -> int | None:
    """1-based rank of ``item`` in ``ranked``, or None if it was not ranked at all."""
    try:
        return ranked.index(item) + 1
    except ValueError:
        return None


def recall_at_k(ranked: Sequence[int], relevant: Collection[int], k: int) -> float:
    if not relevant:
        return 0.0
    return len(set(ranked[:k]) & set(relevant)) / len(relevant)


def hit_at_k(ranked: Sequence[int], relevant: Collection[int], k: int) -> float:
    return 1.0 if set(ranked[:k]) & set(relevant) else 0.0


def reciprocal_rank(ranked: Sequence[int], relevant: Collection[int]) -> float:
    """1 / rank of the first relevant item (0 if none was ranked)."""
    relevant = set(relevant)
    for i, item in enumerate(ranked, start=1):
        if item in relevant:
            return 1.0 / i
    return 0.0


def ndcg_at_k(ranked: Sequence[int], relevant: Collection[int], k: int) -> float:
    """Binary-relevance nDCG@k."""
    relevant = set(relevant)
    if not relevant:
        return 0.0
    dcg = sum(1.0 / log2(i + 1) for i, item in enumerate(ranked[:k], start=1) if item in relevant)
    ideal = sum(1.0 / log2(i + 1) for i in range(1, min(k, len(relevant)) + 1))
    return dcg / ideal


def avoid_rate_at_k(ranked: Sequence[int], avoid: Collection[int], k: int) -> float:
    """Share of the top-k slots taken by series this profile should never be shown."""
    top = ranked[:k]
    if not top:
        return 0.0
    return len(set(top) & set(avoid)) / len(top)


def dominant_genres(liked_genres: Sequence[Collection[int]], min_share: float = 0.4) -> set[int]:
    """Genres present in at least ``min_share`` of the liked series."""
    if not liked_genres:
        return set()
    counts = Counter(g for genres in liked_genres for g in set(genres))
    return {g for g, c in counts.items() if c / len(liked_genres) >= min_share}


def genre_match_at_k(
    ranked: Sequence[int], genres_of: Mapping[int, Collection[int]], target: Collection[int], k: int
) -> float:
    """Share of the top-k that has at least one of the ``target`` genres."""
    top = ranked[:k]
    if not top or not target:
        return 0.0
    target = set(target)
    return sum(1 for item in top if set(genres_of.get(item, ())) & target) / len(top)


def language_match_at_k(
    ranked: Sequence[int], language_of: Mapping[int, str | None], language: str | None, k: int
) -> float:
    top = ranked[:k]
    if not top or language is None:
        return 0.0
    return sum(1 for item in top if language_of.get(item) == language) / len(top)


def majority(values: Sequence[str | None]) -> str | None:
    values = [v for v in values if v]
    return Counter(values).most_common(1)[0][0] if values else None


def genre_jaccard(a: Collection[int], b: Collection[int]) -> float:
    a, b = set(a), set(b)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def intra_list_diversity(ranked: Sequence[int], genres_of: Mapping[int, Collection[int]], k: int) -> float:
    """Mean pairwise genre *dissimilarity* within the top-k (0 = all identical, 1 = no overlap)."""
    pairs = list(combinations(ranked[:k], 2))
    if not pairs:
        return 0.0
    return sum(1.0 - genre_jaccard(genres_of.get(a, ()), genres_of.get(b, ())) for a, b in pairs) / len(pairs)


def popularity_percentiles(popularity: Mapping[int, float | None]) -> dict[int, float]:
    """Map each id to its popularity percentile in the catalog (0 = least popular, 1 = most)."""
    ordered = sorted(popularity, key=lambda i: (popularity[i] or 0.0, i))
    n = len(ordered)
    if n <= 1:
        return dict.fromkeys(ordered, 1.0)
    return {item: idx / (n - 1) for idx, item in enumerate(ordered)}


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0
