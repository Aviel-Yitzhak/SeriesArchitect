"""Pages and JSON API."""

from __future__ import annotations

import logging
from typing import Any

from flask import Blueprint, jsonify, redirect, render_template, request, session, url_for

from series_architect import db
from series_architect.posthog_logs import get_export_logger
from series_architect.recommender import filters as filter_engine
from series_architect.recommender import service
from series_architect.recommender.constants import (
    GENRE_CATEGORIES,
    RATING_DISLIKE,
    RATING_LIKE,
    RATING_SUPER_LIKE,
)

logger = logging.getLogger(__name__)

bp = Blueprint("main", __name__)

RECOMMENDATIONS_COUNT = 15
POSTER_BASE_URL = "https://image.tmdb.org/t/p/w500"

# Below this many series the product is effectively broken (empty rating screen).
MIN_HEALTHY_CATALOG = 100


@bp.route("/health")
def health():
    """
    Liveness + data check, polled by the keep-alive workflow.

    Querying the database on every poll also keeps the free Supabase project
    from being paused for inactivity. Returns 503 when the database is
    unreachable or the catalog is (nearly) empty, so the workflow fails and
    GitHub emails the repo owner.
    """
    try:
        rows = db.fetch_all("SELECT COUNT(*) FROM series")
        catalog_size = int(rows[0][0])
    except Exception:
        logger.exception("Health check: database query failed")
        return jsonify({"status": "error", "database": "unreachable"}), 503

    healthy = catalog_size >= MIN_HEALTHY_CATALOG
    if healthy:
        service.warm_up()  # keep the recommendation caches loaded between visitors
    body = {
        "status": "ok" if healthy else "degraded",
        "database": "ok",
        "catalog_size": catalog_size,
        "min_catalog_size": MIN_HEALTHY_CATALOG,
    }
    return jsonify(body), 200 if healthy else 503


@bp.route("/")
def landing():
    """Landing page that explains the product before asking for ratings."""
    try:
        catalog_size = int(db.fetch_all("SELECT COUNT(*) FROM series")[0][0])
    except Exception:
        logger.exception("Landing: could not count the catalog")
        catalog_size = None
    label = f"{catalog_size:,}" if catalog_size else "Hundreds of"
    return render_template("landing.html", catalog_size=label, hero_posters=_hero_posters())


# Landing page posters: six of the most acclaimed series of all time.
# Game of Thrones, Lost, The Sopranos, Succession, Breaking Bad, The Wire
HERO_SERIES = (1399, 4607, 1398, 76331, 1396, 1438)


def _hero_posters() -> list[str]:
    try:
        rows = db.fetch_all(
            "SELECT tmdb_id, poster_path FROM series WHERE tmdb_id = ANY(%s)", (list(HERO_SERIES),)
        )
    except Exception:
        logger.exception("Landing: could not load hero posters")
        return []
    paths = {tid: path for tid, path in rows if path}
    return [f"{POSTER_BASE_URL}{paths[t]}" for t in HERO_SERIES if t in paths]


@bp.route("/how-it-works")
def how_it_works():
    return render_template("how.html")


@bp.route("/privacy")
def privacy():
    return render_template("privacy.html")


@bp.route("/rate")
def index():
    return render_template("index.html", genres=service.available_genres() or list(GENRE_CATEGORIES.keys()))


@bp.route("/screen-3")
def old_recommendations_url():
    """Old address of the picks page; kept so shared links keep working."""
    return redirect(url_for("main.recommendations_page"), code=301)


@bp.route("/picks")
def recommendations_page():
    return render_template("recommendations.html")


# Rating page order: well-known first (log popularity), lifted by quality
# (ratings and awards), with talk / news / kids / reality shows further down.
# They stay on the page; filters still find them. See recommender/quality.py.
RATING_PAGE_ORDER = (
    "ln(COALESCE(popularity, 0) + 1) * (1 + 0.5 * COALESCE(quality_score, 0))"
    " * (CASE WHEN low_binge THEN 0.5 ELSE 1 END) DESC"
)


def _series_for_rating(series_ids: list[int]) -> list[tuple]:
    query = (
        "SELECT tmdb_id, title_en, poster_path, original_language "
        "FROM series WHERE tmdb_id = ANY(%s) ORDER BY "
    )
    try:
        return db.fetch_all(query + RATING_PAGE_ORDER, (series_ids,))
    except Exception:  # quality columns not there yet
        logger.warning("Rating order by quality unavailable; using popularity")
        return db.fetch_all(query + "popularity DESC", (series_ids,))


@bp.route("/api/get-series", methods=["POST"])
def get_series():
    """Series matching the sidebar filters, best known and most binge-able first."""
    data = request.get_json(silent=True) or {}
    filters = parse_filters(data)

    try:
        series_ids = filter_engine.apply_filters(filters)
        if not series_ids:
            return jsonify({"series": []})

        rows = _series_for_rating(series_ids)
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
    return jsonify({"series": series_list})


@bp.route("/api/series/<int:tmdb_id>")
def series_details(tmdb_id: int):
    """Details for one series, for the info window on the rating page."""
    try:
        rows = service.enrich_recommendations([(tmdb_id, 0.0)])
    except Exception:
        logger.exception("Failed to load details for %s", tmdb_id)
        return jsonify({"error": "Could not load details"}), 500
    if not rows:
        return jsonify({"error": "Not found"}), 404
    details = {k: v for k, v in rows[0].items() if k not in ("score", "match_percentile")}
    return jsonify({"series": details})


@bp.route("/api/save-ratings", methods=["POST"])
def save_ratings():
    data = request.get_json(silent=True) or {}
    ratings = parse_ratings(data.get("ratings"))
    if ratings is None:
        return jsonify({"success": False, "error": "Invalid ratings"}), 400
    session["ratings"] = ratings
    logger.info("Saved %d ratings to session", len(ratings))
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
    return jsonify({"recommendations": recommendations})


def parse_filters(data: dict[str, Any]) -> dict[str, Any]:
    """Turn the sidebar payload into a filter dict for the recommender."""
    filters: dict[str, Any] = {}

    languages = [lang for lang in data.get("languages") or [] if isinstance(lang, str)]
    if languages:
        filters["languages"] = languages

    names = [g for g in data.get("genres") or [] if isinstance(g, str)]
    taxonomy = set(service.available_genres() or ())
    if taxonomy:
        genre_names = [g for g in names if g in taxonomy]
        if genre_names:
            filters["genre_names"] = genre_names
    else:
        genre_ids: list[int] = []
        for name in names:
            genre_ids.extend(GENRE_CATEGORIES.get(name, []))
        if genre_ids:
            filters["genres"] = genre_ids

    decades = [d for d in data.get("decades") or [] if isinstance(d, int)]
    if decades:
        filters["decades"] = decades

    return filters


def parse_ratings(raw: Any) -> dict[str, int] | None:
    """Validate ``{tmdb_id: 1 | 2 | -1}`` (like, super like, dislike); return None if malformed."""
    if not isinstance(raw, dict):
        return None
    ratings: dict[str, int] = {}
    for key, value in raw.items():
        if (
            not str(key).isdigit()
            or type(value) is not int
            or value not in (RATING_LIKE, RATING_SUPER_LIKE, RATING_DISLIKE)
        ):
            return None
        ratings[str(key)] = value
    return ratings
