"""
Recommendation engine constants: feature weights, thresholds and TMDB
reference data. Tune the algorithm here without touching code.
"""

# =====================================
# Feature Weights (must sum to 1.0)
# =====================================
# Tuned with evaluation/offline.py (2026-12-24, 137 test profiles). Keywords
# predict what people watch next much better than the plot embedding did;
# see README "Algorithm" for the before/after table.
# Previous weights: genres .20, keywords .20, embedding .30, year .10,
# country .08, popularity .06, content rating .03, seasons .03
# Second round (same day): sub-genres take .10 (from genres .05, keywords
# .05); preset "v2" in the eval holds the weights before that.
# Fifth round (2026-12-26): co-watch, after fixing the embedding (it was
# always 0) and keyword (10 arbitrary keywords) bugs. On the full 1,560-series
# catalog .35 (preset cw35) let award winners fall to 29% of the top 15, so
# it ships at .25 (preset cw25) with QUALITY_BOOST 1.0.
FEATURE_WEIGHTS = {
    "cowatch": 0.25,  # TMDB "viewers also watched" (etl/cowatch.py)
    "keywords": 0.25,  # Keywords/themes overlap (IDF-weighted Jaccard, all keywords)
    "embedding": 0.13,  # Semantic similarity of the overview text
    "genres": 0.10,  # Genre overlap (Jaccard similarity)
    "subgenres": 0.07,  # Sub-genre overlap (taxonomy, Jaccard)
    "year_proximity": 0.08,  # Release year proximity
    "origin_country": 0.06,  # Same production country
    "popularity": 0.03,  # Similar popularity level
    "content_rating": 0.015,  # Similar age rating
    "number_of_seasons": 0.015,  # Similar length
}

_TOTAL_WEIGHT = sum(FEATURE_WEIGHTS.values())
assert abs(_TOTAL_WEIGHT - 1.0) < 0.001, f"Weights must sum to 1.0, got {_TOTAL_WEIGHT}"

# =====================================
# User Rating Settings
# =====================================
RATING_LIKE = 1
RATING_DISLIKE = -1
RATING_SUPER_LIKE = 2  # "one of my favourites": a like that counts more
SUPER_LIKE_WEIGHT = 3  # a super like counts as this many likes in scoring

MIN_LIKES = 5  # Minimum number of likes required
MIN_TOTAL_RATINGS = 10  # Minimum total ratings (likes + dislikes)

ANCHOR_MULTIPLIER = 2.0  # Weight multiplier for anchor series (is_anchor=True)

# =====================================
# Similarity & Filtering Settings
# =====================================
DISLIKE_EXCLUSION_THRESHOLD = 0.7  # Exclude series with >=0.7 similarity to a dislike
TOP_N_DEFAULT = 10

# =====================================
# Feature Calculation Settings
# =====================================
TOP_KEYWORDS_COUNT = 10  # Use only N keywords per series
DECADE_DIFF_MAX = 10  # Series this many years apart get 0 year similarity
SEASONS_DIFF_MAX = 5  # Series this many seasons apart get 0 length similarity

# =====================================
# Database Query Limits
# =====================================
MAX_CANDIDATES = 10000  # Safety limit on the candidate pool

# =====================================
# TMDB Reference Data
# =====================================
# Users filter by category; each category expands to its TMDB genre ids.
GENRE_CATEGORIES = {
    "Action & Adventure": [10759, 37],
    "Animation": [16],
    "Comedy": [35],
    "Crime": [80],
    "Documentary": [99],
    "Drama": [18, 10766],  # Drama + Soap Opera
    "Family": [10751],
    "Kids": [10762],
    "News": [10763],
    "Reality": [10764],
    "Romance": [10749],
    "Sci-Fi & Fantasy": [10765],
    "Talk Show": [10767],
    "Thriller": [9648],
    "War & Politics": [10768],
}

GENRE_ID_TO_NAME = {
    10759: "Action & Adventure",
    16: "Animation",
    35: "Comedy",
    80: "Crime",
    99: "Documentary",
    18: "Drama",
    10751: "Family",
    10762: "Kids",
    9648: "Mystery",
    10763: "News",
    10764: "Reality",
    10749: "Romance",
    10765: "Sci-Fi & Fantasy",
    10766: "Soap Opera",
    10767: "Talk Show",
    10768: "War & Politics",
    37: "Western",
}

LANGUAGE_NAMES = {
    "en": "English",
    "he": "Hebrew",
    "es": "Spanish",
    "ja": "Japanese",
}


# How a candidate's similarities to each liked series become one score.
#   "mean": average over every like (original behaviour)
#   "top3": average of the 3 most similar likes, so a candidate that closely
#           matches part of a varied taste is not diluted by the rest
#   "blend50": half of each; best in the offline evaluation
SCORE_AGGREGATION = "blend50"

# Split TMDB's merged "Sci-Fi & Fantasy" genre into Sci-Fi, Fantasy, Superhero
# and Supernatural, using keywords (recommender/subgenres.py).
USE_SUBGENRES = True

# Taxonomy from series_tags (recommender/taxonomy.py, filled by etl/genres.py).
# The site always shows the taxonomy genres; these two decide what the engine
# compares. See the README's evaluation section for why genres stay on TMDB.
USE_TAXONOMY_GENRES = False  # IMDb-style main genres cut recall@15 by ~16%
USE_TAXONOMY_SUBGENRES = True

# Ranking prior applied after similarity (recommender/quality.py):
#   score * (1 + QUALITY_BOOST * quality_score) * (1 - LOW_BINGE_PENALTY if low_binge)
# quality_score in [0, 1] blends a vote-weighted IMDb rating and awards
# (etl/quality.py). Raised from .15 to 1.0 with the co-watch signal, which on
# its own pulled award winners in the top 15 down (55% -> 29% on the full
# catalog). At 1.0 a top-quality show can at most double its score.
QUALITY_BOOST = 1.0
LOW_BINGE_PENALTY = 0.2

# Share of the quality that is relative to the series' own language
# (recommender/quality.py). 0 = raw quality only.
QUALITY_LANGUAGE_WEIGHT = 0.5

# Keyword similarity. "idf": all of a series' keywords, weighted Jaccard where
# rare keywords (heist, cartel) count more than common ones (police, murder).
# "top10": the old behavior, which kept 10 arbitrary keywords per series (in
# practice the lowest ids, i.e. the oldest and most generic keywords).
KEYWORD_MODE = "idf"

# Limit picks per leading sub-genre, so 19 varied likes do not come back as 9
# police procedurals. "proportional": each sub-genre gets about its share of
# the likes (similarity.proportional_caps); a number: a fixed cap; None: off.
SUBGENRE_CAP = "proportional"

# Score with numpy matrices (recommender/vectorized.py) instead of one Python
# call per feature per pair. Same numbers, about 10-50x faster.
USE_VECTORIZED = True
