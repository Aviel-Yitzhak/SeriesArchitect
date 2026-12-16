"""Pages and JSON API."""

from __future__ import annotations

import logging
from typing import Any

from flask import Blueprint, current_app, jsonify, render_template, request, session

from series_architect import db
from series_architect.posthog_logs import get_export_logger
from series_architect.recommender import filters as filter_engine
from series_architect.recommender import service
from series_architect.recommender.constants import GENRE_CATEGORIES, RATING_DISLIKE, RATING_LIKE

logger = logging.getLogger(__name__)

bp = Blueprint("main", __name__)

RECOMMENDATIONS_COUNT = 14
POSTER_BASE_URL = "https://image.tmdb.org/t/p/w500"


@bp.route("/")
def index():
    return render_template("index.html", genres=list(GENRE_CATEGORIES.keys()))


def capture_event(event: str, properties: dict[str, Any]) -> None:
    """Send a personless PostHog event; the app has no user accounts. Never raises."""
    client = current_app.extensions.get("posthog")
    if client is None:
        return
    try:
        client.capture(event, properties=properties)
    except Exception:
        logger.debug("PostHog capture failed for %s", event, exc_info=True)


@bp.route("/screen-3")
def recommendations_page():
    return render_template("recommendations.html")


@bp.route("/api/get-series", methods=["POST"])
def get_series():
    """Series matching the sidebar filters, most popular first."""
    data = request.get_json(silent=True) or {}
    filters = parse_filters(data)

    try:
        series_ids = filter_engine.apply_filters(filters)
        if not series_ids:
            return jsonify({"series": []})

        rows = db.fetch_all(
            """
            SELECT tmdb_id, title_en, poster_path, original_language
            FROM series
            WHERE tmdb_id = ANY(%s)
            ORDER BY popularity DESC
            """,
            (series_ids,),
        )
    except Exception:
        logger.exception("Failed to fetch series for filters %s", filters)
        return jsonify({"series": [], "error": "Could not load series"}), 500

    series_list = [
        {
            "tmdb_id": tmdb_id,
            "title": title or "No Title",
            "poster": f"{POSTER_BASE_URL}{poster}" if poster else None,
            "language": language,
        }
        for tmdb_id, title, poster, language in rows
    ]
    capture_event(
        "series_filtered",
        {
            "language_count": len(filters.get("languages", [])),
            "genre_filter_count": len(data.get("genres") or []),
            "decade_count": len(filters.get("decades", [])),
            "result_count": len(series_list),
        },
    )
    return jsonify({"series": series_list})


@bp.route("/api/save-ratings", methods=["POST"])
def save_ratings():
    data = request.get_json(silent=True) or {}
    ratings = parse_ratings(data.get("ratings"))
    if ratings is None:
        return jsonify({"success": False, "error": "Invalid ratings"}), 400
    session["ratings"] = ratings
    logger.info("Saved %d ratings to session", len(ratings))
    capture_event(
        "ratings_saved",
        {
            "rating_count": len(ratings),
            "like_count": sum(1 for r in ratings.values() if r == RATING_LIKE),
            "dislike_count": sum(1 for r in ratings.values() if r == RATING_DISLIKE),
        },
    )
    return jsonify({"success": True})


@bp.route("/api/get-recommendations", methods=["POST"])
def get_recommendations():
    ratings = session.get("ratings", {})
    if not ratings:
        return jsonify({"recommendations": [], "error": "No ratings found in session"}), 400

    user_ratings = [(int(tmdb_id), rating, False) for tmdb_id, rating in ratings.items()]
    try:
        recommendations = service.get_recommendations(user_ratings=user_ratings, top_n=RECOMMENDATIONS_COUNT)
    except Exception:
        logger.exception("Failed to compute recommendations")
        get_export_logger().error(
            "recommendation computation failed", extra={"rating_count": len(user_ratings)}
        )
        return jsonify({"recommendations": [], "error": "Could not compute recommendations"}), 500

    get_export_logger().info(
        "recommendations generated",
        extra={"rating_count": len(user_ratings), "recommendation_count": len(recommendations)},
    )
    capture_event(
        "recommendations_generated",
        {"rating_count": len(user_ratings), "recommendation_count": len(recommendations)},
    )
    return jsonify({"recommendations": recommendations})


def parse_filters(data: dict[str, Any]) -> dict[str, Any]:
    """Turn the sidebar payload into a filter dict for the recommender."""
    filters: dict[str, Any] = {}

    languages = [lang for lang in data.get("languages") or [] if isinstance(lang, str)]
    if languages:
        filters["languages"] = languages

    genre_ids: list[int] = []
    for name in data.get("genres") or []:
        genre_ids.extend(GENRE_CATEGORIES.get(name, []))
    if genre_ids:
        filters["genres"] = genre_ids

    decades = [d for d in data.get("decades") or [] if isinstance(d, int)]
    if decades:
        filters["decades"] = decades

    return filters


def parse_ratings(raw: Any) -> dict[str, int] | None:
    """Validate ``{tmdb_id: 1 | -1}``; return None if malformed."""
    if not isinstance(raw, dict):
        return None
    ratings: dict[str, int] = {}
    for key, value in raw.items():
        if not str(key).isdigit() or type(value) is not int or value not in (RATING_LIKE, RATING_DISLIKE):
            return None
        ratings[str(key)] = value
    return ratings
