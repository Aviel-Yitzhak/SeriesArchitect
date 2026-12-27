"""
Public entry point of the recommendation engine.
The web layer calls ``get_recommendations()`` from here.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from series_architect import db
from series_architect.recommender import features, quality, vectorized
from series_architect.recommender.constants import TOP_N_DEFAULT
from series_architect.recommender.features import get_series_data, preload_series_data
from series_architect.recommender.filters import apply_filters
from series_architect.recommender.similarity import get_recommendations as calc_recommendations
from series_architect.recommender.taxonomy import SUBGENRE_BY_SLUG, SUBGENRES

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
    tags = get_tags(ids)
    genres = get_genre_names(ids, tags)
    titles_he, awards = get_titles_and_awards(ids)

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
                "subgenres": tags.get(tmdb_id, ([], []))[1],
                "awards": awards.get(tmdb_id, {}),
            }
        )
    return recommendations


_WARMING = threading.Event()


def warm_up() -> bool:
    """Load the whole catalog into the caches in a background thread, if needed.

    Called from /health, which the keep-alive workflow polls every 10 minutes,
    so the 6-hour cache refresh happens off a visitor's request. Returns True
    when a warm-up was started.
    """
    if features.cache_is_warm() or _WARMING.is_set():
        return False
    _WARMING.set()

    def run():
        try:
            ids = apply_filters({})
            preload_series_data(ids)
            vectorized.get_matrix(ids)
            logger.info("Cache warmed: %d series", len(features._SERIES_CACHE))
        except Exception:
            logger.exception("Cache warm-up failed")
        finally:
            _WARMING.clear()

    threading.Thread(target=run, name="cache-warm-up", daemon=True).start()
    return True


def get_major_awards(tmdb_ids: list[int]) -> dict[int, dict[str, int]]:
    """Prestigious award wins per series, e.g. {"Emmy": 4, "Golden Globe": 1} (etl/quality.py)."""
    try:
        rows = db.fetch_all(
            "SELECT tmdb_id, major_awards FROM series WHERE tmdb_id = ANY(%s) AND major_awards IS NOT NULL",
            (tmdb_ids,),
        )
    except Exception:  # column not created yet
        return {}
    return {tid: dict(awards) for tid, awards in rows if awards}


def get_genre_names(tmdb_ids: list[int], tags=None) -> dict[int, list[str]]:
    """Main genres (taxonomy) per series, TMDB genre names for untagged series."""
    tags = get_tags(tmdb_ids) if tags is None else tags
    result = {tid: genres for tid, (genres, _) in tags.items() if genres}
    missing = [tid for tid in tmdb_ids if tid not in result]
    if missing:
        result.update(_tmdb_genre_names(missing))
    return result


def get_tags(tmdb_ids: list[int]) -> dict[int, tuple[list[str], list[str]]]:
    """Main genres and sub-genre display names per series, from series_tags.

    Uses the rows loaded with the catalog when all are cached (no query).
    """
    cached = {tid: features.cached_tag_rows(tid) for tid in tmdb_ids}
    if all(v is not None for v in cached.values()):
        rows = [(tid, tag, kind, source) for tid, items in cached.items() for tag, kind, source in items]
    else:
        try:
            rows = db.fetch_all(
                "SELECT tmdb_id, tag, kind, source FROM series_tags WHERE tmdb_id = ANY(%s)", (tmdb_ids,)
            )
        except Exception:  # table not created yet
            return {}
    result: dict[int, tuple[list[str], list[str]]] = {}
    # Keyword sub-genres before embedding ones; names in taxonomy order.
    order = {s.slug: i for i, s in enumerate(SUBGENRES)}
    rows = sorted(rows, key=lambda r: (r[2], r[3] != "keywords", order.get(r[1], 0), r[1]))
    for tid, tag, kind, _ in rows:
        genres, subs = result.setdefault(tid, ([], []))
        if kind == "genre":
            genres.append(tag)
        elif tag in SUBGENRE_BY_SLUG:
            subs.append(SUBGENRE_BY_SLUG[tag].name)
    return result


_GENRE_LIST_CACHE: dict[str, Any] = {"at": 0.0, "value": None}
GENRE_LIST_TTL_SECONDS = 15 * 60
MIN_SERIES_PER_GENRE = 3


def available_genres() -> list[str] | None:
    """Main genres to filter by (3+ series each), or None before enrichment."""
    now = time.monotonic()
    if _GENRE_LIST_CACHE["value"] is not None and now - _GENRE_LIST_CACHE["at"] < GENRE_LIST_TTL_SECONDS:
        return _GENRE_LIST_CACHE["value"] or None
    try:
        rows = db.fetch_all(
            "SELECT tag FROM series_tags WHERE kind = 'genre' "
            "GROUP BY tag HAVING count(*) >= %s ORDER BY tag",
            (MIN_SERIES_PER_GENRE,),
        )
        value = [r[0] for r in rows]
    except Exception:  # table missing or DB down: fall back, retry next time
        return None
    _GENRE_LIST_CACHE.update(at=now, value=value)
    return value or None


def _tmdb_genre_names(tmdb_ids: list[int]) -> dict[int, list[str]]:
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


def get_titles_and_awards(tmdb_ids: list[int]) -> tuple[dict[int, str], dict[int, dict[str, int]]]:
    """Hebrew titles and prestigious award wins: from the caches, else one query."""
    awards_cached = {tid: quality.cached_awards(tid) for tid in tmdb_ids}
    if all(a is not None for a in awards_cached.values()) and all(
        t in features._SERIES_CACHE for t in tmdb_ids
    ):
        titles = {tid: get_series_data(tid).get("title_he") for tid in tmdb_ids}
        return {t: v for t, v in titles.items() if v}, {t: a for t, a in awards_cached.items() if a}
    try:
        rows = db.fetch_all(
            "SELECT tmdb_id, title_he, major_awards FROM series WHERE tmdb_id = ANY(%s)", (tmdb_ids,)
        )
    except Exception:  # major_awards not created yet
        return get_hebrew_titles(tmdb_ids), {}
    titles = {tid: title for tid, title, _ in rows if title}
    awards = {tid: dict(a) for tid, _, a in rows if a}
    return titles, awards


def get_hebrew_titles(tmdb_ids: list[int]) -> dict[int, str]:
    rows = db.fetch_all("SELECT tmdb_id, title_he FROM series WHERE tmdb_id = ANY(%s)", (tmdb_ids,))
    return {tmdb_id: title for tmdb_id, title in rows if title}
