from datetime import date

import pytest

from series_architect.recommender import features
from series_architect.recommender.constants import TOP_KEYWORDS_COUNT


def series(tmdb_id, **overrides):
    data = {
        "tmdb_id": tmdb_id,
        "title_en": f"Show {tmdb_id}",
        "popularity": 50.0,
        "origin_country": "US",
        "first_air_date": date(2010, 1, 1),
        "content_rating": "TV-14",
        "number_of_seasons": 3,
        "embedding": None,
    }
    data.update(overrides)
    return data


def load(*items, genres=None, keywords=None):
    genres = genres or {}
    keywords = keywords or {}
    for item in items:
        tid = item["tmdb_id"]
        features._SERIES_CACHE[tid] = item
        features._GENRES_CACHE[tid] = set(genres.get(tid, ()))
        features._KEYWORDS_CACHE[(tid, TOP_KEYWORDS_COUNT)] = set(keywords.get(tid, ()))


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [({1, 2}, {1, 2}, 1.0), ({1, 2}, {2, 3}, 1 / 3), (set(), {1}, 0.0), ({1}, {2}, 0.0)],
)
def test_jaccard(a, b, expected):
    assert features.jaccard_similarity(a, b) == pytest.approx(expected)


def test_year_proximity_decays_linearly():
    load(series(1), series(2, first_air_date=date(2015, 6, 1)), series(3, first_air_date=date(2025, 1, 1)))
    assert features.calculate_year_proximity(1, 2) == pytest.approx(0.5)
    assert features.calculate_year_proximity(1, 3) == 0.0


def test_missing_date_gives_zero():
    load(series(1), series(2, first_air_date=None))
    assert features.calculate_year_proximity(1, 2) == 0.0


def test_origin_country():
    load(series(1), series(2), series(3, origin_country="IL"))
    assert features.calculate_origin_country_similarity(1, 2) == 1.0
    assert features.calculate_origin_country_similarity(1, 3) == 0.0


def test_popularity_identical_is_one():
    load(series(1), series(2))
    assert features.calculate_popularity_similarity(1, 2) == pytest.approx(1.0)


def test_seasons_similarity():
    load(series(1, number_of_seasons=1), series(2, number_of_seasons=6), series(3, number_of_seasons=None))
    assert features.calculate_seasons_similarity(1, 2) == 0.0
    assert features.calculate_seasons_similarity(1, 3) == 0.0


def test_content_rating_unknown_maps_to_middle():
    load(series(1, content_rating="TV-PG"), series(2, content_rating="12+"))
    assert features.calculate_content_rating_similarity(1, 2) == 1.0


def test_embedding_similarity_parses_pgvector_strings():
    load(series(1, embedding="[1,0,0]"), series(2, embedding="[1,0,0]"), series(3, embedding="[-1,0,0]"))
    assert features.calculate_embedding_similarity(1, 2) == pytest.approx(1.0)
    assert features.calculate_embedding_similarity(1, 3) == pytest.approx(0.0)


def test_weighted_similarity_of_identical_series():
    load(
        series(1, embedding="[1,2,3]"),
        series(2, embedding="[1,2,3]"),
        genres={1: {18}, 2: {18}},
        keywords={1: {5}, 2: {5}},
    )
    features._TAGS_CACHE.update({1: ({"Drama"}, {"sitcom"}), 2: ({"Drama"}, {"sitcom"})})
    assert features.calculate_weighted_similarity(1, 2) == pytest.approx(1.0)


def test_batch_skips_self():
    load(series(1), series(2))
    ids = [cid for cid, _ in features.calculate_similarities_batch(1, [1, 2])]
    assert ids == [2]


def test_cache_expires_after_ttl(monkeypatch):
    from series_architect.recommender import features

    features.clear_cache()
    features._SERIES_CACHE[1] = {"tmdb_id": 1}
    monkeypatch.setattr(
        features, "_cache_loaded_at", features.time.monotonic() - features.CACHE_TTL_SECONDS - 1
    )
    features._expire_cache_if_stale()
    assert features._SERIES_CACHE == {}
