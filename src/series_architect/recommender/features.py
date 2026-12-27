"""
Series Architect - Feature Builder Module

Builds numerical feature vectors for each series.
These vectors are used to calculate cosine similarity between series.
"""

import logging
import math
import threading
import time
from math import log10

import numpy as np

from series_architect.db import fetch_all as fetch_query
from series_architect.recommender import quality
from series_architect.recommender.constants import (
    DECADE_DIFF_MAX,
    FEATURE_WEIGHTS,
    KEYWORD_MODE,
    SEASONS_DIFF_MAX,
    TOP_KEYWORDS_COUNT,
    USE_SUBGENRES,
    USE_TAXONOMY_GENRES,
    USE_TAXONOMY_SUBGENRES,
)
from series_architect.recommender.subgenres import (
    ALL_SUBGENRE_KEYWORDS,
    SCI_FI_FANTASY_GENRE_ID,
    expand_genres,
    subgenres_from_keywords,
)
from series_architect.recommender.taxonomy import main_genres as taxonomy_main_genres

logger = logging.getLogger(__name__)


# =====================================
# Cache for optimization
# =====================================
_SERIES_CACHE = {}
_GENRES_CACHE = {}
_KEYWORDS_CACHE = {}
_SUBGENRES_CACHE = {}  # tmdb_id -> sub-genre ids, see subgenres.py

_TAGS_CACHE = {}  # tmdb_id -> (main genres, sub-genre slugs) from series_tags
_TAG_ROWS = {}  # tmdb_id -> [(tag, kind, source)], for display (service.get_tags)
_KEYWORDS_ALL = {}  # tmdb_id -> all keyword ids
_KEYWORD_IDF = {}  # keyword id -> inverse document frequency over the catalog
_KEYWORD_IDF_MAX = [1.0]  # idf of an unseen keyword (the rarest), computed once per load
_RECS = {}  # tmdb_id -> {rec_id: rank} from series_recs (TMDB "viewers also watched")
# Series whose own recommendation lists are ignored (the offline eval blocks
# its seeds, whose lists are the ground truth).
cowatch_blocked: set[int] = set()
COWATCH_LIST_LENGTH = 40
keyword_mode = KEYWORD_MODE
embedding_mode = "cos"  # "half" = the old (cosine + 1) / 2, for the eval

# Switches for the offline eval (compare genre models on the same data):
#   taxonomy_enabled      genre feature uses IMDb-style main genres (series_tags)
#   subgenres_enabled     genre feature uses TMDB genres with Sci-Fi & Fantasy
#                         split (when taxonomy_enabled is off)
#   tag_subgenres_enabled the sub-genre feature uses taxonomy sub-genres
taxonomy_enabled = USE_TAXONOMY_GENRES
subgenres_enabled = USE_SUBGENRES
tag_subgenres_enabled = USE_TAXONOMY_SUBGENRES

# The catalog is refreshed weekly from TMDB. Without an expiry a long-running
# server would keep serving the data it loaded at startup.
CACHE_TTL_SECONDS = 6 * 60 * 60
_cache_loaded_at = time.monotonic()


def clear_cache():
    """Clear all caches (useful for testing)."""
    global _SERIES_CACHE, _GENRES_CACHE, _KEYWORDS_CACHE, _SUBGENRES_CACHE, _TAGS_CACHE, _cache_loaded_at
    _SERIES_CACHE = {}
    _GENRES_CACHE = {}
    _KEYWORDS_CACHE = {}
    _SUBGENRES_CACHE = {}
    _TAGS_CACHE = {}
    _TAG_ROWS.clear()
    _KEYWORDS_ALL.clear()
    _KEYWORD_IDF.clear()
    _RECS.clear()
    quality.clear_cache()
    _cache_loaded_at = time.monotonic()


def _expire_cache_if_stale():
    if time.monotonic() - _cache_loaded_at > CACHE_TTL_SECONDS:
        clear_cache()


_LOAD_LOCK = threading.Lock()


def cache_is_warm(min_series: int = 100) -> bool:
    """True when the caches hold a fresh catalog (see warm-up in service.py)."""
    fresh = time.monotonic() - _cache_loaded_at <= CACHE_TTL_SECONDS
    return fresh and len(_SERIES_CACHE) >= min_series


def preload_series_data(tmdb_ids):
    """
    Bulk-loads series data, genres, and keywords for many IDs at once,
    filling the caches so individual lookups become instant (no DB round-trip).
    Dramatically reduces network round-trips when the DB is remote.

    Serialized with a lock, so a request waits for a background warm-up that
    is already loading instead of loading the same data twice.
    """
    with _LOAD_LOCK:
        _preload_series_data(tmdb_ids)


def _preload_series_data(tmdb_ids):
    _expire_cache_if_stale()
    ids_to_fetch = list(set(tmdb_ids) - set(_SERIES_CACHE.keys()))
    if not ids_to_fetch:
        return

    placeholders = ",".join(["%s"] * len(ids_to_fetch))

    # 1. Bulk load series data
    query = f"""
        SELECT tmdb_id, title_en, overview, popularity, poster_path,
               original_language, origin_country, status, adult,
               first_air_date, last_air_date, number_of_seasons,
               number_of_episodes, content_rating, vote_average, embedding::text, title_he
        FROM series WHERE tmdb_id IN ({placeholders})
    """
    rows = fetch_query(query, tuple(ids_to_fetch))
    for row in rows:
        _SERIES_CACHE[row[0]] = {
            "tmdb_id": row[0],
            "title_en": row[1],
            "overview": row[2],
            "popularity": row[3],
            "poster_path": row[4],
            "original_language": row[5],
            "origin_country": row[6],
            "status": row[7],
            "adult": row[8],
            "first_air_date": row[9],
            "last_air_date": row[10],
            "number_of_seasons": row[11],
            "number_of_episodes": row[12],
            "content_rating": row[13],
            "vote_average": row[14],
            "embedding": _unit_vector(row[15]),
            "title_he": row[16],
        }

    # 2. Bulk load genres
    query_g = f"SELECT tmdb_id, genre_id FROM series_genres WHERE tmdb_id IN ({placeholders})"
    genres_map = {}
    for tid, gid in fetch_query(query_g, tuple(ids_to_fetch)):
        genres_map.setdefault(tid, set()).add(gid)
    for tid in ids_to_fetch:
        _GENRES_CACHE[tid] = genres_map.get(tid, set())

    # 3. Bulk load keywords (top N per config)
    query_k = f"SELECT tmdb_id, keyword_id FROM series_keywords WHERE tmdb_id IN ({placeholders})"
    keywords_map = {}
    for tid, kid in fetch_query(query_k, tuple(ids_to_fetch)):
        keywords_map.setdefault(tid, set()).add(kid)
    for tid in ids_to_fetch:
        _KEYWORDS_CACHE[(tid, TOP_KEYWORDS_COUNT)] = set(
            list(keywords_map.get(tid, set()))[:TOP_KEYWORDS_COUNT]
        )
        _KEYWORDS_ALL[tid] = keywords_map.get(tid, set())
    if not _KEYWORD_IDF:
        _load_keyword_idf()

    # 4. Sub-genres for the merged "Sci-Fi & Fantasy" genre, from all keywords
    sf_ids = [tid for tid in ids_to_fetch if SCI_FI_FANTASY_GENRE_ID in _GENRES_CACHE[tid]]
    for tid in sf_ids:
        _SUBGENRES_CACHE[tid] = set()
    if sf_ids:
        _load_subgenres(sf_ids)

    # 5. Main genres and sub-genres from the taxonomy (etl/genres.py)
    _load_tags(ids_to_fetch)

    # 6. Quality prior (etl/quality.py)
    quality.preload(ids_to_fetch)

    # 7. Co-watch lists (etl/cowatch.py)
    _load_recs(ids_to_fetch)


def _load_recs(tmdb_ids):
    placeholders = ",".join(["%s"] * len(tmdb_ids))
    try:
        rows = fetch_query(
            f"SELECT tmdb_id, rec_id, rank FROM series_recs WHERE tmdb_id IN ({placeholders})",
            tuple(tmdb_ids),
        )
    except Exception:  # table not created yet
        logger.warning("series_recs unavailable; no co-watch signal")
        return
    for tid, rec, rank in rows:
        _RECS.setdefault(tid, {})[rec] = rank


def _load_keyword_idf():
    """idf = ln((N + 1) / (df + 1)) + 1 over every series in the catalog."""
    total = fetch_query("SELECT count(*) FROM series")[0][0]
    for kid, df in fetch_query("SELECT keyword_id, count(*) FROM series_keywords GROUP BY keyword_id"):
        _KEYWORD_IDF[kid] = math.log((total + 1) / (df + 1)) + 1
    _KEYWORD_IDF_MAX[0] = max(_KEYWORD_IDF.values(), default=1.0)


def _load_tags(tmdb_ids):
    placeholders = ",".join(["%s"] * len(tmdb_ids))
    try:
        rows = fetch_query(
            f"SELECT tmdb_id, tag, kind, source FROM series_tags WHERE tmdb_id IN ({placeholders})",
            tuple(tmdb_ids),
        )
    except Exception:  # table not created yet: fall back to TMDB genres
        logger.warning("series_tags unavailable; using TMDB genres")
        return
    for tid, tag, kind, source in rows:
        genres, subs = _TAGS_CACHE.setdefault(tid, (set(), set()))
        (genres if kind == "genre" else subs).add(tag)
        _TAG_ROWS.setdefault(tid, []).append((tag, kind, source))


def cached_tag_rows(tmdb_id):
    """(tag, kind, source) rows loaded with the catalog, or None if not loaded."""
    if tmdb_id not in _SERIES_CACHE:
        return None
    return _TAG_ROWS.get(tmdb_id, [])


def _load_subgenres(tmdb_ids):
    placeholders = ",".join(["%s"] * len(tmdb_ids))
    query = f"""
        SELECT sk.tmdb_id, k.name
        FROM series_keywords sk JOIN keywords k ON k.keyword_id = sk.keyword_id
        WHERE sk.tmdb_id IN ({placeholders}) AND lower(k.name) = ANY(%s)
    """
    names = {}
    for tid, name in fetch_query(query, (*tmdb_ids, list(ALL_SUBGENRE_KEYWORDS))):
        names.setdefault(tid, []).append(name)
    for tid in tmdb_ids:
        _SUBGENRES_CACHE[tid] = subgenres_from_keywords(names.get(tid, []))


# =====================================
# Data Fetching Functions
# =====================================


def get_series_data(tmdb_id):
    """
    Fetch all data for a series from database.
    Uses caching to avoid repeated queries.

    Returns:
        dict: Series data or None if not found
    """
    if tmdb_id in _SERIES_CACHE:
        return _SERIES_CACHE[tmdb_id]

    query = """
        SELECT tmdb_id, title_en, overview, popularity, poster_path,
               original_language, origin_country, status, adult,
               first_air_date, last_air_date, number_of_seasons,
               number_of_episodes, content_rating, vote_average, embedding
        FROM series
        WHERE tmdb_id = %s
    """

    result = fetch_query(query, (tmdb_id,))

    if not result:
        return None

    row = result[0]
    data = {
        "tmdb_id": row[0],
        "title_en": row[1],
        "overview": row[2],
        "popularity": row[3],
        "poster_path": row[4],
        "original_language": row[5],
        "origin_country": row[6],
        "status": row[7],
        "adult": row[8],
        "first_air_date": row[9],
        "last_air_date": row[10],
        "number_of_seasons": row[11],
        "number_of_episodes": row[12],
        "content_rating": row[13],
        "vote_average": row[14],
        "embedding": row[15],
    }

    _SERIES_CACHE[tmdb_id] = data
    return data


def get_series_genres(tmdb_id):
    """
    Genres of a series. With the taxonomy on: IMDb-style main genre names from
    series_tags, or the TMDB genres mapped onto those names when the series
    has no tags yet. With it off: TMDB genre ids, with "Sci-Fi & Fantasy"
    replaced by its sub-genres when enabled. Uses caching.

    Returns:
        set: genre names (taxonomy) or genre ids
    """
    if tmdb_id not in _GENRES_CACHE:
        query = "SELECT genre_id FROM series_genres WHERE tmdb_id = %s"
        _GENRES_CACHE[tmdb_id] = set(row[0] for row in fetch_query(query, (tmdb_id,)))
    genres = _GENRES_CACHE[tmdb_id]
    if taxonomy_enabled:
        if tmdb_id in _TAGS_CACHE and _TAGS_CACHE[tmdb_id][0]:
            return _TAGS_CACHE[tmdb_id][0]
        return taxonomy_main_genres(genres, (), ())
    if not subgenres_enabled or SCI_FI_FANTASY_GENRE_ID not in genres:
        return genres
    if tmdb_id not in _SUBGENRES_CACHE:
        _load_subgenres([tmdb_id])
    return expand_genres(genres, _SUBGENRES_CACHE[tmdb_id])


def get_series_tag_subgenres(tmdb_id):
    """Sub-genre slugs from series_tags (empty when none or not loaded)."""
    tags = _TAGS_CACHE.get(tmdb_id)
    return tags[1] if tags else set()


def _cowatch_weight(source, target):
    if source in cowatch_blocked:
        return 0.0
    rank = _RECS.get(source, {}).get(target)
    if rank is None:
        return 0.0
    return 1.0 - (rank - 1) / COWATCH_LIST_LENGTH


def calculate_cowatch_similarity(tmdb_id_a, tmdb_id_b):
    """
    Co-watch: 1.0 when b is first in a's TMDB "viewers also watched" list (or
    the reverse), falling linearly to 0.025 at rank 40, 0 when absent.
    """
    return max(_cowatch_weight(tmdb_id_a, tmdb_id_b), _cowatch_weight(tmdb_id_b, tmdb_id_a))


def calculate_subgenres_similarity(tmdb_id_a, tmdb_id_b):
    """Jaccard over taxonomy sub-genres; 0 when switched off."""
    if not tag_subgenres_enabled:
        return 0.0
    return jaccard_similarity(get_series_tag_subgenres(tmdb_id_a), get_series_tag_subgenres(tmdb_id_b))


def get_series_subgenres(tmdb_id):
    """Sub-genre ids of a "Sci-Fi & Fantasy" series (empty for others)."""
    genres = _GENRES_CACHE.get(tmdb_id)
    if genres is None or SCI_FI_FANTASY_GENRE_ID not in genres:
        return set()
    if tmdb_id not in _SUBGENRES_CACHE:
        _load_subgenres([tmdb_id])
    return _SUBGENRES_CACHE[tmdb_id]


def get_series_keywords(tmdb_id, top_n=None):
    """
    Get list of keyword_ids for a series.
    Uses caching.

    Args:
        tmdb_id: Series ID
        top_n: Limit to top N keywords (optional)

    Returns:
        set: Set of keyword_ids
    """
    cache_key = (tmdb_id, top_n)

    if cache_key in _KEYWORDS_CACHE:
        return _KEYWORDS_CACHE[cache_key]

    # Note: TMDB doesn't provide keyword weights, so we just take first N
    query = "SELECT keyword_id FROM series_keywords WHERE tmdb_id = %s"

    if top_n:
        query += " LIMIT %s"

    params = (tmdb_id, top_n) if top_n else (tmdb_id,)
    results = fetch_query(query, params)

    keywords = set(row[0] for row in results)
    _KEYWORDS_CACHE[cache_key] = keywords

    return keywords


# =====================================
# Feature Calculation Functions
# =====================================


def jaccard_similarity(set_a, set_b):
    """
    Calculate Jaccard similarity between two sets.

    Formula: |A ∩ B| / |A ∪ B|

    Returns:
        float: Similarity score between 0 and 1
    """
    if not set_a or not set_b:
        return 0.0

    intersection = len(set_a & set_b)
    union = len(set_a | set_b)

    if union == 0:
        return 0.0

    return intersection / union


def calculate_genres_similarity(tmdb_id_a, tmdb_id_b):
    """
    Calculate genre similarity using Jaccard index.

    Returns:
        float: Similarity score between 0 and 1
    """
    genres_a = get_series_genres(tmdb_id_a)
    genres_b = get_series_genres(tmdb_id_b)

    return jaccard_similarity(genres_a, genres_b)


def weighted_jaccard(set_a, set_b, weight):
    if not set_a or not set_b:
        return 0.0
    shared = sum(weight(k) for k in set_a & set_b)
    if not shared:
        return 0.0
    return shared / sum(weight(k) for k in set_a | set_b)


def _all_keywords(tmdb_id):
    if tmdb_id not in _KEYWORDS_ALL:
        _KEYWORDS_ALL[tmdb_id] = get_series_keywords(tmdb_id)
    return _KEYWORDS_ALL[tmdb_id]


def calculate_keywords_similarity(tmdb_id_a, tmdb_id_b):
    """
    Keyword similarity. "idf" mode: weighted Jaccard over all keywords, where
    a keyword's weight is its inverse document frequency, so sharing "heist"
    says more than sharing "police". "top10": plain Jaccard on 10 keywords.

    Returns:
        float: Similarity score between 0 and 1
    """
    if keyword_mode == "idf":
        a, b = _all_keywords(tmdb_id_a), _all_keywords(tmdb_id_b)
        if not a or not b or a.isdisjoint(b):
            return 0.0
        default = _KEYWORD_IDF_MAX[0]
        return weighted_jaccard(a, b, lambda k: _KEYWORD_IDF.get(k, default))
    keywords_a = get_series_keywords(tmdb_id_a, top_n=TOP_KEYWORDS_COUNT)
    keywords_b = get_series_keywords(tmdb_id_b, top_n=TOP_KEYWORDS_COUNT)

    return jaccard_similarity(keywords_a, keywords_b)


def calculate_year_proximity(tmdb_id_a, tmdb_id_b):
    """
    Calculate year proximity based on first air date.

    Formula: max(0, 1 - year_diff / DECADE_DIFF_MAX)

    Returns:
        float: Similarity score between 0 and 1
    """
    data_a = get_series_data(tmdb_id_a)
    data_b = get_series_data(tmdb_id_b)

    if not data_a or not data_b:
        return 0.0

    date_a = data_a.get("first_air_date")
    date_b = data_b.get("first_air_date")

    if not date_a or not date_b:
        return 0.0

    year_a = date_a.year
    year_b = date_b.year

    year_diff = abs(year_a - year_b)

    # Normalize: 0 years = 1.0, DECADE_DIFF_MAX years = 0.0
    similarity = max(0, 1 - (year_diff / DECADE_DIFF_MAX))

    return similarity


def calculate_origin_country_similarity(tmdb_id_a, tmdb_id_b):
    """
    Calculate origin country similarity (binary: 1 if same, 0 if different).

    Returns:
        float: 1.0 if same country, 0.0 otherwise
    """
    data_a = get_series_data(tmdb_id_a)
    data_b = get_series_data(tmdb_id_b)

    if not data_a or not data_b:
        return 0.0

    country_a = data_a.get("origin_country")
    country_b = data_b.get("origin_country")

    if not country_a or not country_b:
        return 0.0

    return 1.0 if country_a == country_b else 0.0


def calculate_popularity_similarity(tmdb_id_a, tmdb_id_b):
    """
    Calculate popularity similarity using log-normalized distance.

    Uses log scale to reduce impact of extreme popularity differences.

    Returns:
        float: Similarity score between 0 and 1
    """
    data_a = get_series_data(tmdb_id_a)
    data_b = get_series_data(tmdb_id_b)

    if not data_a or not data_b:
        return 0.0

    pop_a = data_a.get("popularity", 0)
    pop_b = data_b.get("popularity", 0)

    if pop_a <= 0 or pop_b <= 0:
        return 0.0

    # Log normalization to reduce extreme differences
    log_a = log10(1 + pop_a)
    log_b = log10(1 + pop_b)

    # Calculate normalized distance
    max_log = max(log_a, log_b)
    if max_log == 0:
        return 1.0

    distance = abs(log_a - log_b) / max_log
    similarity = 1.0 - distance

    return max(0.0, similarity)


def calculate_content_rating_similarity(tmdb_id_a, tmdb_id_b):
    """
    Calculate content rating similarity using ordinal distance.

    Rating order: TV-Y < TV-Y7 < TV-G < TV-PG < TV-14 < TV-MA

    Returns:
        float: Similarity score between 0 and 1
    """
    # Rating hierarchy (lower number = more restrictive)
    RATING_ORDER = {
        "TV-Y": 0,
        "TV-Y7": 1,
        "TV-G": 2,
        "TV-PG": 3,
        "TV-14": 4,
        "TV-MA": 5,
        "NR": 3,  # Not Rated = assume middle ground
    }

    data_a = get_series_data(tmdb_id_a)
    data_b = get_series_data(tmdb_id_b)

    if not data_a or not data_b:
        return 0.0

    rating_a = data_a.get("content_rating", "NR")
    rating_b = data_b.get("content_rating", "NR")

    # Get ordinal values
    ord_a = RATING_ORDER.get(rating_a, 3)  # Default to middle
    ord_b = RATING_ORDER.get(rating_b, 3)

    # Calculate distance (max distance is 5)
    distance = abs(ord_a - ord_b)
    similarity = 1.0 - (distance / 5.0)

    return max(0.0, similarity)


def calculate_seasons_similarity(tmdb_id_a, tmdb_id_b):
    """
    Calculate similarity based on number of seasons.

    Formula: max(0, 1 - season_diff / SEASONS_DIFF_MAX)

    Returns:
        float: Similarity score between 0 and 1
    """
    data_a = get_series_data(tmdb_id_a)
    data_b = get_series_data(tmdb_id_b)

    if not data_a or not data_b:
        return 0.0

    seasons_a = data_a.get("number_of_seasons", 0)
    seasons_b = data_b.get("number_of_seasons", 0)

    if seasons_a is None or seasons_b is None:
        return 0.0

    if seasons_a == 0 or seasons_b == 0:
        return 0.0

    season_diff = abs(seasons_a - seasons_b)
    similarity = max(0, 1 - (season_diff / SEASONS_DIFF_MAX))

    return similarity


# =====================================
# Weighted Similarity Calculation
# =====================================


def calculate_weighted_similarity(tmdb_id_a, tmdb_id_b, weights=None):
    """
    Calculate overall weighted similarity between two series.

    Args:
        tmdb_id_a: First series ID
        tmdb_id_b: Second series ID
        weights: Custom weights dict (uses FEATURE_WEIGHTS if None)

    Returns:
        float: Weighted similarity score between 0 and 1
    """
    if weights is None:
        weights = FEATURE_WEIGHTS

    # Calculate individual feature similarities
    similarities = {
        "genres": calculate_genres_similarity(tmdb_id_a, tmdb_id_b),
        "subgenres": calculate_subgenres_similarity(tmdb_id_a, tmdb_id_b),
        "cowatch": calculate_cowatch_similarity(tmdb_id_a, tmdb_id_b),
        "keywords": calculate_keywords_similarity(tmdb_id_a, tmdb_id_b),
        "year_proximity": calculate_year_proximity(tmdb_id_a, tmdb_id_b),
        "origin_country": calculate_origin_country_similarity(tmdb_id_a, tmdb_id_b),
        "popularity": calculate_popularity_similarity(tmdb_id_a, tmdb_id_b),
        "content_rating": calculate_content_rating_similarity(tmdb_id_a, tmdb_id_b),
        "number_of_seasons": calculate_seasons_similarity(tmdb_id_a, tmdb_id_b),
        "embedding": calculate_embedding_similarity(tmdb_id_a, tmdb_id_b),
    }

    # Calculate weighted sum
    total_similarity = 0.0
    for feature, weight in weights.items():
        if feature in similarities:
            total_similarity += similarities[feature] * weight

    if logger.isEnabledFor(logging.DEBUG):
        details = ", ".join(f"{f}={v:.3f}" for f, v in similarities.items())
        logger.debug("%s vs %s: %s -> %.3f", tmdb_id_a, tmdb_id_b, details, total_similarity)

    return total_similarity


# =====================================
# Batch Operations
# =====================================


def calculate_similarities_batch(reference_id, candidate_ids, weights=None):
    """
    Calculate similarities between one reference series and multiple candidates.

    Args:
        reference_id: Reference series ID
        candidate_ids: List of candidate series IDs
        weights: Custom weights dict (optional)

    Returns:
        list: List of tuples (candidate_id, similarity_score)
    """
    results = []

    for candidate_id in candidate_ids:
        if candidate_id == reference_id:
            continue  # Skip self-comparison

        similarity = calculate_weighted_similarity(reference_id, candidate_id, weights)
        results.append((candidate_id, similarity))

    return results


def _unit_vector(raw):
    """pgvector text -> unit-length numpy array (or None), parsed once at load."""
    vec = _parse_vector(raw)
    if vec is None:
        return None
    norm = np.linalg.norm(vec)
    return vec / norm if norm else None


def _parse_vector(raw):
    """Converts the raw string/list returned from pgvector into a numpy array."""
    if raw is None:
        return None
    if isinstance(raw, str):
        return np.array([float(x) for x in raw.strip("[]").split(",")])
    return np.array(raw)


def calculate_embedding_similarity(tmdb_id_a, tmdb_id_b):
    """
    Semantic similarity of the overviews (cosine of the embeddings).
    Captures tone/theme similarity that genres/keywords miss.

    "cos" mode returns max(0, cosine). The old (cosine + 1) / 2 squeezed every
    pair into about 0.55-0.9, so the signal barely told shows apart.
    """
    data_a = get_series_data(tmdb_id_a)
    data_b = get_series_data(tmdb_id_b)

    if not data_a or not data_b:
        return 0.0

    vec_a = data_a.get("embedding")
    vec_b = data_b.get("embedding")
    if not isinstance(vec_a, np.ndarray):
        vec_a = data_a["embedding"] = _unit_vector(vec_a)
    if not isinstance(vec_b, np.ndarray):
        vec_b = data_b["embedding"] = _unit_vector(vec_b)
    if vec_a is None or vec_b is None:
        return 0.0

    if embedding_mode == "zero":  # the old bug: preloaded series had no embedding
        return 0.0
    cosine = float(np.dot(vec_a, vec_b))
    if embedding_mode == "half":
        return (cosine + 1) / 2
    return max(0.0, cosine)
