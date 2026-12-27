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
        features._KEYWORDS_ALL[tid] = set(keywords.get(tid, ()))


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
    features._RECS.update({1: {2: 1}})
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


def test_idf_keywords_value_rare_overlap_more(monkeypatch):
    features.clear_cache()
    # 1 and 2 share a common keyword (10); 1 and 3 share a rare one (20)
    features._KEYWORDS_ALL.update({1: {10, 20, 30}, 2: {10, 40, 50}, 3: {20, 60, 70}})
    features._KEYWORD_IDF.update({10: 1.1, 20: 4.0, 30: 3.0, 40: 3.0, 50: 3.0, 60: 3.0, 70: 3.0})
    monkeypatch.setattr(features, "keyword_mode", "idf")
    assert features.calculate_keywords_similarity(1, 3) > features.calculate_keywords_similarity(1, 2)
    features.clear_cache()


def test_cap_by_subgenre_limits_one_kind():
    from series_architect.recommender.similarity import cap_by_subgenre

    features.clear_cache()
    for tid in range(1, 7):
        features._TAGS_CACHE[tid] = ({"Crime"}, {"police-procedural"} if tid <= 4 else {"heist-con"})
    scored = [(t, 1 - t / 10) for t in range(1, 7)]
    assert [t for t, _ in cap_by_subgenre(scored, 4, 2)] == [1, 2, 5, 6]
    assert [t for t, _ in cap_by_subgenre(scored, 6, 2)] == [1, 2, 5, 6, 3, 4]
    features.clear_cache()


def test_cowatch_is_symmetric_rank_based_and_respects_blocking(monkeypatch):
    features.clear_cache()
    features._RECS.update({1: {2: 1, 3: 40}, 4: {1: 11}})
    assert features.calculate_cowatch_similarity(1, 2) == 1.0
    assert features.calculate_cowatch_similarity(2, 1) == 1.0
    assert features.calculate_cowatch_similarity(1, 3) == pytest.approx(0.025)
    assert features.calculate_cowatch_similarity(1, 4) == pytest.approx(0.75)
    assert features.calculate_cowatch_similarity(2, 3) == 0.0
    monkeypatch.setattr(features, "cowatch_blocked", {1})
    assert features.calculate_cowatch_similarity(1, 2) == 0.0
    assert features.calculate_cowatch_similarity(1, 4) == pytest.approx(0.75)  # 4's own list still counts
    features.clear_cache()


def test_proportional_caps_follow_the_likes():
    from series_architect.recommender.similarity import cap_by_subgenre, proportional_caps

    features.clear_cache()
    likes = list(range(100, 119))  # 19 likes, 3 of them police procedurals
    for i, tid in enumerate(likes):
        features._TAGS_CACHE[tid] = ({"Drama"}, {"police-procedural"} if i < 3 else {"family-drama"})
    caps, default = proportional_caps(likes, 15)
    assert caps["police-procedural"] == 4 and caps["family-drama"] == 14 and default == 2
    for tid in range(1, 11):
        features._TAGS_CACHE[tid] = ({"Crime"}, {"police-procedural"})
    for tid in range(11, 21):
        features._TAGS_CACHE[tid] = ({"Drama"}, {"family-drama"})
    scored = [(t, 1 - t / 100) for t in range(1, 21)]
    top = [t for t, _ in cap_by_subgenre(scored, 15, (caps, default))]
    assert sum(t <= 10 for t in top) == 5  # 4 by cap + 1 refill at the end
    assert top[:4] == [1, 2, 3, 4] and top[4] == 11
    features.clear_cache()


def test_enrichment_uses_caches_without_queries(monkeypatch):
    from series_architect.recommender import quality, service

    features.clear_cache()
    features._SERIES_CACHE[7] = {"tmdb_id": 7, "title_en": "Mr. Robot", "title_he": "מר רובוט"}
    features._TAG_ROWS[7] = [("Drama", "genre", "imdb"), ("psychological-thriller", "subgenre", "keywords")]
    quality._QUALITY_CACHE[7] = (0.9, False, 2, "en")
    quality._AWARDS[7] = {"Emmy": 2}

    def no_db(*args, **kwargs):
        raise AssertionError("query not expected")

    monkeypatch.setattr(service.db, "fetch_all", no_db)
    titles, awards = service.get_titles_and_awards([7])
    assert titles == {7: "מר רובוט"} and awards == {7: {"Emmy": 2}}
    assert service.get_tags([7]) == {7: (["Drama"], ["Psychological Thriller"])}
    features.clear_cache()
