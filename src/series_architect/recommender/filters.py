"""
Pre-filters the series catalog based on user preferences, reducing the
candidate pool before similarity calculation.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from series_architect import db
from series_architect.recommender.constants import MAX_CANDIDATES

logger = logging.getLogger(__name__)


def build_filter_query(filters: dict[str, Any]) -> tuple[str, list[Any]]:
    """
    Build the SQL for the candidate pool.

    ``filters`` keys (all optional; a missing/empty value means "don't filter"):
        languages: ['en', 'ko']
        status:    ['Running', 'Ended']
        decades:   [2000, 2010]   (a series matches if it aired during the decade)
        genres:    [18, 80]       (TMDB genre ids)
        genre_names: ['Crime', 'Sci-Fi']  (taxonomy main genres, series_tags)

    Values within one filter are OR-ed; different filters are AND-ed.
    """
    query_parts = ["SELECT DISTINCT s.tmdb_id FROM series s"]
    where: list[str] = []
    params: list[Any] = []

    if has_excluded_column():  # hidden series: award-show broadcasts (etl/quality.py)
        where.append("NOT s.excluded")

    if filters.get("languages"):
        langs = [lang for lang in filters["languages"] if lang != OTHER_LANGUAGE]
        parts = []
        if langs:
            parts.append(f"s.original_language IN ({_placeholders(langs)})")
            params.extend(langs)
        if OTHER_LANGUAGE in filters["languages"]:
            parts.append(f"s.original_language NOT IN ({_placeholders(MAIN_LANGUAGES)})")
            params.extend(MAIN_LANGUAGES)
        where.append("(" + " OR ".join(parts) + ")")

    if filters.get("status"):
        where.append(f"s.status IN ({_placeholders(filters['status'])})")
        params.extend(filters["status"])

    if filters.get("decades"):
        decade_conditions = []
        for decade in filters["decades"]:
            decade_conditions.append(
                "((EXTRACT(YEAR FROM s.first_air_date) >= %s "
                "AND EXTRACT(YEAR FROM s.first_air_date) < %s) OR "
                "(s.last_air_date IS NOT NULL AND EXTRACT(YEAR FROM s.last_air_date) >= %s "
                "AND EXTRACT(YEAR FROM s.last_air_date) < %s) OR "
                "(EXTRACT(YEAR FROM s.first_air_date) < %s "
                "AND (s.last_air_date IS NULL OR EXTRACT(YEAR FROM s.last_air_date) >= %s)))"
            )
            params.extend([decade, decade + 10, decade, decade + 10, decade + 10, decade])
        where.append(f"({' OR '.join(decade_conditions)})")

    if filters.get("genres"):
        query_parts.append("JOIN series_genres sg ON s.tmdb_id = sg.tmdb_id")
        where.append(f"sg.genre_id IN ({_placeholders(filters['genres'])})")
        params.extend(filters["genres"])

    if filters.get("genre_names"):
        where.append(
            "EXISTS (SELECT 1 FROM series_tags t WHERE t.tmdb_id = s.tmdb_id AND t.kind = 'genre' "
            f"AND t.tag IN ({_placeholders(filters['genre_names'])}))"
        )
        params.extend(filters["genre_names"])

    if where:
        query_parts.append("WHERE " + " AND ".join(where))

    query_parts.append("LIMIT %s")
    params.append(MAX_CANDIDATES)

    return " ".join(query_parts), params


def apply_filters(filters: dict[str, Any]) -> list[int]:
    """Return the tmdb_ids that pass all filters."""
    query, params = build_filter_query(filters)
    candidate_ids = [row[0] for row in db.fetch_all(query, params)]
    logger.debug("Filters %s -> %d candidates", filters, len(candidate_ids))
    return candidate_ids


def get_all_series_ids() -> list[int]:
    return [row[0] for row in db.fetch_all("SELECT tmdb_id FROM series LIMIT %s", (MAX_CANDIDATES,))]


_EXCLUDED_CHECK = {"value": None, "at": 0.0}


def has_excluded_column() -> bool:
    """Whether series.excluded exists yet (checked every 10 minutes until it does)."""
    now = time.monotonic()
    if _EXCLUDED_CHECK["value"] or (_EXCLUDED_CHECK["value"] is False and now - _EXCLUDED_CHECK["at"] < 600):
        return bool(_EXCLUDED_CHECK["value"])
    try:
        rows = db.fetch_all(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'series' AND column_name = 'excluded'"
        )
        value = bool(rows)
    except Exception:
        value = False
    _EXCLUDED_CHECK.update(value=value, at=now)
    return value


# Languages with their own filter chip; "other" means every other language.
MAIN_LANGUAGES = ("en", "he", "es", "ja")
OTHER_LANGUAGE = "other"


def _placeholders(values: list[Any]) -> str:
    return ",".join(["%s"] * len(values))
