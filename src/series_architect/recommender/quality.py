"""
Ranking prior: well-made, award-winning, binge-able series rank a little higher.

The prior multiplies the similarity score, so it only reorders candidates that
are already similar to the user's likes:

    score * (1 + QUALITY_BOOST * quality) * (1 - LOW_BINGE_PENALTY)  # low binge only

quality_score and low_binge come from etl/quality.py (IMDb ratings,
Wikidata awards, and talk / news / kids / reality genres).

Language-relative quality: Israeli and other non-English shows have far fewer
IMDb votes and almost no awards on Wikidata, so the raw score favours English
shows. With QUALITY_LANGUAGE_WEIGHT w, the quality used is

    (1 - w) * quality_score + w * (percentile of quality_score within its language)

so the best Israeli shows rank like the best of their language, not like an
average English show.
"""

from __future__ import annotations

import logging

from series_architect.db import fetch_all
from series_architect.recommender.constants import (
    LOW_BINGE_PENALTY,
    QUALITY_BOOST,
    QUALITY_LANGUAGE_WEIGHT,
)

logger = logging.getLogger(__name__)

# tmdb_id -> (quality, low_binge, award wins, original language)
_QUALITY_CACHE: dict[int, tuple[float, bool, int, str | None]] = {}
_PERCENTILE: dict[int, float] = {}
_AWARDS: dict[int, dict[str, int]] = {}  # prestigious award wins, for display
language_weight = QUALITY_LANGUAGE_WEIGHT  # switch for the offline eval


def clear_cache() -> None:
    _QUALITY_CACHE.clear()
    _PERCENTILE.clear()
    _AWARDS.clear()


def preload(tmdb_ids) -> None:
    ids = [t for t in tmdb_ids if t not in _QUALITY_CACHE]
    if not ids:
        return
    try:
        rows = fetch_all(
            "SELECT tmdb_id, quality_score, low_binge, award_wins, original_language "
            "FROM series WHERE tmdb_id = ANY(%s)",
            (ids,),
        )
    except Exception:  # columns not created yet: no prior
        logger.warning("quality columns unavailable; ranking without the prior")
        return
    for tid, q, low, wins, lang in rows:
        _QUALITY_CACHE[tid] = (float(q or 0.0), bool(low), int(wins or 0), lang)
    _PERCENTILE.clear()
    try:
        for tid, awards in fetch_all(
            "SELECT tmdb_id, major_awards FROM series WHERE tmdb_id = ANY(%s) AND major_awards IS NOT NULL",
            (ids,),
        ):
            _AWARDS[tid] = dict(awards)
    except Exception:  # column not created yet
        pass


def cached_awards(tmdb_id: int) -> dict[str, int] | None:
    """Award wins loaded with the catalog ({} if none), or None if not loaded."""
    if tmdb_id not in _QUALITY_CACHE:
        return None
    return _AWARDS.get(tmdb_id, {})


def _percentiles() -> dict[int, float]:
    if not _PERCENTILE and _QUALITY_CACHE:
        by_lang: dict[str | None, list[tuple[float, int]]] = {}
        for tid, (q, _, _, lang) in _QUALITY_CACHE.items():
            by_lang.setdefault(lang, []).append((q, tid))
        for items in by_lang.values():
            items.sort()
            n = len(items)
            for i, (_, tid) in enumerate(items):
                _PERCENTILE[tid] = i / (n - 1) if n > 1 else 0.5
    return _PERCENTILE


def get(tmdb_id: int) -> tuple[float, bool, int]:
    q, low, wins, _ = _QUALITY_CACHE.get(tmdb_id, (0.0, False, 0, None))
    return q, low, wins


def effective_quality(tmdb_id: int, weight: float | None = None) -> float:
    weight = language_weight if weight is None else weight
    q = get(tmdb_id)[0]
    if not weight or tmdb_id not in _QUALITY_CACHE:
        return q
    return (1 - weight) * q + weight * _percentiles().get(tmdb_id, 0.0)


def prior(tmdb_id: int, boost: float | None = None, penalty: float | None = None) -> float:
    boost = QUALITY_BOOST if boost is None else boost
    penalty = LOW_BINGE_PENALTY if penalty is None else penalty
    _, low, _ = get(tmdb_id)
    return (1 + boost * effective_quality(tmdb_id)) * (1 - penalty if low else 1.0)
