"""
Ranking prior: well-made, award-winning, binge-able series rank a little higher.

The prior multiplies the similarity score, so it only reorders candidates that
are already similar to the user's likes:

    score * (1 + QUALITY_BOOST * quality_score) * (1 - LOW_BINGE_PENALTY)  # low binge only

quality_score and low_binge come from etl/quality.py (IMDb ratings,
Wikidata awards, and talk / news / kids / reality genres).
"""

from __future__ import annotations

import logging

from series_architect.db import fetch_all
from series_architect.recommender.constants import LOW_BINGE_PENALTY, QUALITY_BOOST

logger = logging.getLogger(__name__)

_QUALITY_CACHE: dict[int, tuple[float, bool, int]] = {}  # tmdb_id -> (quality, low_binge, award wins)


def clear_cache() -> None:
    _QUALITY_CACHE.clear()


def preload(tmdb_ids) -> None:
    ids = [t for t in tmdb_ids if t not in _QUALITY_CACHE]
    if not ids:
        return
    try:
        rows = fetch_all(
            "SELECT tmdb_id, quality_score, low_binge, award_wins FROM series WHERE tmdb_id = ANY(%s)", (ids,)
        )
    except Exception:  # columns not created yet: no prior
        logger.warning("quality columns unavailable; ranking without the prior")
        return
    for tid, q, low, wins in rows:
        _QUALITY_CACHE[tid] = (float(q or 0.0), bool(low), int(wins or 0))


def get(tmdb_id: int) -> tuple[float, bool, int]:
    return _QUALITY_CACHE.get(tmdb_id, (0.0, False, 0))


def prior(tmdb_id: int, boost: float | None = None, penalty: float | None = None) -> float:
    boost = QUALITY_BOOST if boost is None else boost
    penalty = LOW_BINGE_PENALTY if penalty is None else penalty
    q, low, _ = get(tmdb_id)
    return (1 + boost * q) * (1 - penalty if low else 1.0)
