import datetime as dt
import random

import numpy as np
import pytest

from series_architect.recommender import features, vectorized
from series_architect.recommender.constants import FEATURE_WEIGHTS, TOP_KEYWORDS_COUNT
from series_architect.recommender.similarity import aggregate_similarities


@pytest.fixture
def synthetic_catalog(monkeypatch):
    rng = random.Random(3)
    features.clear_cache()
    ids = list(range(1, 41))
    for tid in ids:
        vec = np.array([rng.gauss(0, 1) for _ in range(8)], dtype=np.float32)
        features._SERIES_CACHE[tid] = {
            "tmdb_id": tid,
            "first_air_date": dt.date(rng.randint(1990, 2024), 1, 1) if rng.random() > 0.1 else None,
            "origin_country": rng.choice([["US"], ["GB"], ["IL"], ["US", "GB"], None]),
            "popularity": rng.choice([0, 3.5, 40.0, 250.0, rng.random() * 100]),
            "content_rating": rng.choice(["TV-MA", "TV-14", "TV-PG", None, "XX"]),
            "number_of_seasons": rng.choice([None, 0, 1, 3, 8]),
            "embedding": vec / np.linalg.norm(vec) if rng.random() > 0.1 else None,
        }
        features._GENRES_CACHE[tid] = set(rng.sample([18, 35, 80, 9648, 10759], rng.randint(0, 3)))
        features._TAGS_CACHE[tid] = ({"Drama"}, set(rng.sample(["a", "b", "c", "d"], rng.randint(0, 2))))
        kws = set(rng.sample(range(100, 130), rng.randint(0, 6)))
        features._KEYWORDS_ALL[tid] = kws
        features._KEYWORDS_CACHE[(tid, TOP_KEYWORDS_COUNT)] = set(list(kws)[:TOP_KEYWORDS_COUNT])
        features._RECS[tid] = {r: i + 1 for i, r in enumerate(rng.sample(ids, rng.randint(0, 6))) if r != tid}
    features._KEYWORD_IDF.update({k: 1 + rng.random() * 3 for k in range(100, 125)})  # 125-129 unseen
    features._KEYWORD_IDF_MAX[0] = max(features._KEYWORD_IDF.values())
    monkeypatch.setattr(features, "taxonomy_enabled", False)
    monkeypatch.setattr(features, "subgenres_enabled", False)
    monkeypatch.setattr(features, "tag_subgenres_enabled", True)
    yield ids
    features.clear_cache()
    vectorized._MATRIX.update(key=None, value=None)


@pytest.mark.parametrize("keyword_mode", ["idf", "top10"])
@pytest.mark.parametrize("embedding_mode", ["cos", "half", "zero"])
def test_matches_the_scalar_features_pair_by_pair(
    synthetic_catalog, monkeypatch, keyword_mode, embedding_mode
):
    monkeypatch.setattr(features, "keyword_mode", keyword_mode)
    monkeypatch.setattr(features, "embedding_mode", embedding_mode)
    monkeypatch.setattr(features, "cowatch_blocked", {5})
    weights = {k: 1.0 for k in FEATURE_WEIGHTS}  # every feature counts, so any mismatch shows
    weights.update(FEATURE_WEIGHTS)
    matrix = vectorized.get_matrix(synthetic_catalog)
    for a in synthetic_catalog:
        row = matrix.similarity_to(a, weights)
        for b in synthetic_catalog:
            if a == b:
                continue
            expected = features.calculate_weighted_similarity(a, b, weights)
            assert row[matrix.index[b]] == pytest.approx(expected, abs=1e-6), (a, b)


def test_aggregation_matches():
    rng = random.Random(1)
    sims = np.array([[rng.random() for _ in range(7)] for _ in range(5)])
    for method in ("mean", "max", "top3", "blend50", "blend70"):
        got = vectorized.aggregate_rows(sims, method)
        for j in range(sims.shape[1]):
            assert got[j] == pytest.approx(aggregate_similarities(list(sims[:, j]), method))


def test_scores_and_exclusions_match_the_loop(synthetic_catalog, monkeypatch):
    from series_architect.recommender import similarity

    profile = {"liked_ids": [1, 2, 3, 3, 9], "disliked_ids": [4]}
    candidates = synthetic_catalog
    monkeypatch.setattr(similarity, "USE_VECTORIZED", False)
    slow = similarity.calculate_recommendation_scores(profile, candidates)
    slow_ex = similarity.get_exclusion_list([4, 7], candidates, threshold=0.4)
    monkeypatch.setattr(similarity, "USE_VECTORIZED", True)
    fast = similarity.calculate_recommendation_scores(profile, candidates)
    fast_ex = similarity.get_exclusion_list([4, 7], candidates, threshold=0.4)
    assert [c for c, _ in fast] == [c for c, _ in slow]
    assert [s for _, s in fast] == pytest.approx([s for _, s in slow])
    assert fast_ex == slow_ex
