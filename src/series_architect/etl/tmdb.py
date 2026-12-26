"""TMDB extraction and database loading for a single series."""

import logging

import requests

from series_architect.config import get_settings
from series_architect.db import execute

logger = logging.getLogger(__name__)

TMDB_API = "https://api.themoviedb.org/3"
REQUEST_TIMEOUT = 15


def tmdb_headers() -> dict[str, str]:
    token = get_settings().tmdb_token.get_secret_value()
    return {"Authorization": f"Bearer {token}", "accept": "application/json"}


def tmdb_get(path: str, **params) -> dict:
    response = requests.get(
        f"{TMDB_API}{path}", headers=tmdb_headers(), params=params, timeout=REQUEST_TIMEOUT
    )
    response.raise_for_status()
    return response.json()


def discover_series_ids(lang_code="en", sort_by="popularity.desc", pages=1):
    """
    Fetches a list of series IDs from TMDB based on language and popularity.

    :param lang_code: The original language to filter by (e.g., 'en', 'es', 'he').
    :param sort_by: Sorting criterion (default: popularity. Desc).
    :param pages: Number of pages to fetch (20 items per page).
    :return: A list of integer TMDB IDs.
    """
    all_ids = []
    for page in range(1, pages + 1):
        try:
            data = tmdb_get(
                "/discover/tv",
                language="he-IL",
                sort_by=sort_by,
                page=page,
                with_original_language=lang_code,
            )
            all_ids.extend(s["id"] for s in data.get("results", []))
        except requests.RequestException:
            logger.exception("Error discovering page %s", page)

    return all_ids


def find_tmdb_tv_id(imdb_id):
    """TMDB TV id for an IMDb id, or None (TMDB /find)."""
    try:
        data = tmdb_get(f"/find/{imdb_id}", external_source="imdb_id")
    except requests.RequestException:
        logger.exception("Error finding %s", imdb_id)
        return None
    results = data.get("tv_results") or []
    return results[0]["id"] if results else None


def clean_date(date_str):
    """
    Helper function to convert empty date strings to None (NULL in SQL).
    """
    if not date_str or date_str.strip() == "":
        return None
    return date_str


def fetch_raw_data(tmdb_id):
    """
    Fetches comprehensive data for a single series from TMDB.
    Aggregates data from multiple endpoints: Details (HE/EN), Keywords, Providers, and Content Ratings.
    Applies logic for Status normalization, Country fixing, and TBA providers.

    :param tmdb_id: The TMDB ID of the series.
    :return: A dictionary containing processed series data, or None if failed.
    """
    try:
        # 1. Fetch basic info in Hebrew
        data_he = tmdb_get(f"/tv/{tmdb_id}", language="he-IL")

        # 2. Fetch basic info in English (titles, overview, poster)
        data_en = tmdb_get(f"/tv/{tmdb_id}", language="en-US")

        # 3. Fetch Keywords
        keywords_data = tmdb_get(f"/tv/{tmdb_id}/keywords")

        # 4. Fetch Watch Providers
        providers_data = tmdb_get(f"/tv/{tmdb_id}/watch/providers")

        # 5. Fetch Content Ratings
        ratings_data = tmdb_get(f"/tv/{tmdb_id}/content_ratings")

        # Extract Content Rating (Prefer 'IL', fallback to 'US')
        content_rating = "NR"
        for r in ratings_data.get("results", []):
            if r["iso_3166_1"] == "IL":
                content_rating = r["rating"]
                break
            elif r["iso_3166_1"] == "US" and content_rating == "NR":
                content_rating = r["rating"]

        # --- Status Normalization Logic ---
        raw_status = data_he.get("status")
        final_status = raw_status
        if raw_status == "Returning Series":
            final_status = "Running"
        elif raw_status in ["Ended", "Canceled"]:
            final_status = "Ended"

        # --- Origin Country Logic ---
        # Checks if list exists instead of defaulting blindly
        origin_country = "Unknown"
        countries_list = data_he.get("origin_country", [])
        if countries_list and len(countries_list) > 0:
            origin_country = countries_list[0]

        # --- Providers Logic (TBA Support) ---
        # Path: results -> IL -> flatrate
        # Using .get() ensures no crash if keys are missing
        il_providers = providers_data.get("results", {}).get("IL", {}).get("flatrate", [])

        # A virtual 'TBA' provider stands in when none are known
        final_providers = il_providers or [{"provider_id": 0, "provider_name": "TBA", "logo_path": None}]

        return {
            "tmdb_id": tmdb_id,
            "title_he": data_he.get("name"),
            "title_en": data_en.get("name"),
            # English first: the interface is in English and the summary also
            # feeds the semantic embeddings. Hebrew only when English is missing.
            "overview": data_en.get("overview") or data_he.get("overview"),
            "popularity": data_he.get("popularity"),
            "poster_path": data_en.get("poster_path") or data_he.get("poster_path"),
            "vote_average": data_en.get("vote_average"),
            "original_language": data_he.get("original_language"),
            "origin_country": origin_country,
            "status": final_status,
            "adult": data_he.get("adult", False),
            "first_air_date": clean_date(data_he.get("first_air_date")),
            "last_air_date": clean_date(data_he.get("last_air_date")),
            "number_of_seasons": data_he.get("number_of_seasons"),
            "number_of_episodes": data_he.get("number_of_episodes"),
            "content_rating": content_rating,
            "genres": data_he.get("genres", []),
            "keywords": keywords_data.get("results", []),
            "providers": final_providers,
        }

    except (requests.RequestException, KeyError, ValueError):
        logger.exception("Error fetching raw data for ID %s", tmdb_id)
        return None


def save_to_db(data):
    """
    Saves the processed data to the database using Upsert logic.
    Handles Series, Genres, Keywords, and Providers tables.
    """
    if not data:
        return

    # 1. Series Table (Upsert)
    query_series = """
            INSERT INTO series (
                tmdb_id, title_he, title_en, overview, popularity, poster_path,
                original_language, origin_country, status, adult,
                first_air_date, last_air_date, number_of_seasons, number_of_episodes,
                content_rating, vote_average
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (tmdb_id) DO UPDATE SET
                title_he = EXCLUDED.title_he,
                title_en = EXCLUDED.title_en,
                overview = EXCLUDED.overview,
                popularity = EXCLUDED.popularity,
                poster_path = EXCLUDED.poster_path,
                status = EXCLUDED.status,
                origin_country = EXCLUDED.origin_country,
                number_of_seasons = EXCLUDED.number_of_seasons,
                number_of_episodes = EXCLUDED.number_of_episodes,
                content_rating = EXCLUDED.content_rating,
                vote_average = EXCLUDED.vote_average;
        """
    execute(
        query_series,
        (
            data["tmdb_id"],
            data["title_he"],
            data["title_en"],
            data["overview"],
            data["popularity"],
            data["poster_path"],
            data["original_language"],
            data["origin_country"],
            data["status"],
            data["adult"],
            data["first_air_date"],
            data["last_air_date"],
            data["number_of_seasons"],
            data["number_of_episodes"],
            data["content_rating"],
            data["vote_average"],
        ),
    )

    # 2. Genres
    for genre in data["genres"]:
        execute(
            "INSERT INTO genres (genre_id, genre_name, main_category) VALUES (%s, %s, %s) "
            "ON CONFLICT (genre_id) DO NOTHING",
            (genre["id"], genre["name"], genre["name"]),
        )
        execute(
            "INSERT INTO series_genres (tmdb_id, genre_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (data["tmdb_id"], genre["id"]),
        )

    # 3. Keywords
    for kw in data["keywords"]:
        execute(
            "INSERT INTO keywords (keyword_id, name) VALUES (%s, %s) ON CONFLICT (keyword_id) DO NOTHING",
            (kw["id"], kw["name"]),
        )
        execute(
            "INSERT INTO series_keywords (tmdb_id, keyword_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (data["tmdb_id"], kw["id"]),
        )

    # 4. Providers
    # Clean old availability for IL before inserting new data
    execute("DELETE FROM series_availability WHERE tmdb_id = %s AND country_code = 'IL'", (data["tmdb_id"],))

    for prov in data["providers"]:
        execute(
            "INSERT INTO streaming_providers (provider_id, provider_name, logo_path) VALUES (%s, %s, %s) "
            "ON CONFLICT (provider_id) DO NOTHING",
            (prov["provider_id"], prov["provider_name"], prov["logo_path"]),
        )
        execute(
            "INSERT INTO series_availability (tmdb_id, provider_id, country_code) VALUES (%s, %s, 'IL') "
            "ON CONFLICT DO NOTHING",
            (data["tmdb_id"], prov["provider_id"]),
        )
