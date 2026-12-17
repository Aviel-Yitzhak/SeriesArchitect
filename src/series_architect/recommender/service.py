"""
Public entry point of the recommendation engine.
The web layer calls ``get_recommendations()`` from here.
"""

from __future__ import annotations

import logging
from typing import Any

from series_architect import db
from series_architect.recommender.constants import TOP_N_DEFAULT
from series_architect.recommender.features import get_series_data, preload_series_data
from series_architect.recommender.filters import apply_filters
from series_architect.recommender.similarity import get_recommendations as calc_recommendations

logger = logging.getLogger(__name__)

UserRating = tuple[int, int, bool]


def get_recommendations(
    user_ratings: list[UserRating],
    filters: dict[str, Any] | None = None,
    top_n: int | None = None,
    weights: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """
    Get personalized series recommendations.

    Args:
        user_ratings: ``[(tmdb_id, rating, is_anchor), ...]`` where rating is 1 (like) or -1 (dislike).
        filters: Optional filter dict, see ``filters.build_filter_query``.
        top_n: Number of recommendations (default ``TOP_N_DEFAULT``).
        weights: Optional custom feature weights.

    Returns:
        Recommendation dicts sorted by score, highest first.
    """
    top_n = top_n or TOP_N_DEFAULT
    filters = filters or {}

    candidate_ids = apply_filters(filters)
    if not candidate_ids:
        logger.info("No candidates after filtering %s", filters)
        return []

    # Bulk-load everything needed for scoring (avoids one query per pair)
    all_relevant_ids = list(set(candidate_ids) | {uid for uid, _, _ in user_ratings})
    preload_series_data(all_relevant_ids)

    scored = calc_recommendations(
        user_ratings=user_ratings,
        candidate_ids=candidate_ids,
        filters=filters,
        top_n=top_n,
        weights=weights,
        with_percentile=True,
    )
    logger.info(
        "Generated %d recommendations from %d ratings and %d candidates",
        len(scored),
        len(user_ratings),
        len(candidate_ids),
    )
    return enrich_recommendations(scored)


def enrich_recommendations(scored_results: list[tuple]) -> list[dict[str, Any]]:
    """Attach display metadata to ``(tmdb_id, score[, percentile])`` tuples."""
    if not scored_results:
        return []

    ids = [row[0] for row in scored_results]
    genres = get_genre_names(ids)
    titles_he = get_hebrew_titles(ids)

    recommendations = []
    for row in scored_results:
        tmdb_id, score = row[0], row[1]
        percentile = row[2] if len(row) > 2 else None
        data = get_series_data(tmdb_id)
        if not data:
            continue
        first_air = data.get("first_air_date")
        recommendations.append(
            {
                "tmdb_id": tmdb_id,
                "title_en": data.get("title_en", "Unknown"),
                "title_he": titles_he.get(tmdb_id),
                "score": round(score, 3),
                "match_percentile": percentile,
                "poster_path": data.get("poster_path"),
                "overview": data.get("overview"),
                "popularity": data.get("popularity"),
                "vote_average": data.get("vote_average"),
                "first_air_date": str(first_air) if first_air else None,
                "status": data.get("status"),
                "origin_country": data.get("origin_country"),
                "number_of_seasons": data.get("number_of_seasons"),
                "number_of_episodes": data.get("number_of_episodes"),
                "content_rating": data.get("content_rating"),
                "genres": genres.get(tmdb_id, []),
            }
        )
    return recommendations


def get_genre_names(tmdb_ids: list[int]) -> dict[int, list[str]]:
    rows = db.fetch_all(
        """
        SELECT sg.tmdb_id, g.genre_name
        FROM series_genres sg
        JOIN genres g ON sg.genre_id = g.genre_id
        WHERE sg.tmdb_id = ANY(%s)
        """,
        (tmdb_ids,),
    )
    result: dict[int, list[str]] = {}
    for tmdb_id, name in rows:
        result.setdefault(tmdb_id, []).append(name)
    return result


def get_hebrew_titles(tmdb_ids: list[int]) -> dict[int, str]:
    rows = db.fetch_all("SELECT tmdb_id, title_he FROM series WHERE tmdb_id = ANY(%s)", (tmdb_ids,))
    return {tmdb_id: title for tmdb_id, title in rows if title}
