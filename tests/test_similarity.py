import pytest

from series_architect.recommender import similarity


def ratings(likes, dislikes=()):
    return [(i, 1, False) for i in likes] + [(i, -1, False) for i in dislikes]


def test_profile_counts_anchors_twice():
    profile = similarity.build_user_profile([(1, 1, True), (2, 1, False), (3, -1, False)])
    assert profile["liked_ids"] == [1, 1, 2]
    assert profile["anchor_ids"] == [1]
    assert profile["disliked_ids"] == [3]


@pytest.mark.parametrize(
    ("user_ratings", "valid"),
    [
        ([], False),
        (ratings(range(4), range(10, 20)), False),  # too few likes
        (ratings(range(5), range(10, 14)), False),  # too few total
        (ratings(range(5), range(10, 15)), True),
    ],
)
def test_validate_user_ratings(user_ratings, valid):
    assert similarity.validate_user_ratings(user_ratings)[0] is valid


@pytest.fixture
def fake_similarity(monkeypatch):
    """Similarity = 1 when ids share parity, else 0.1."""

    def sim(a, b, weights=None):
        return 1.0 if a % 2 == b % 2 else 0.1

    monkeypatch.setattr(similarity, "USE_VECTORIZED", False)  # the fake replaces the scalar path
    monkeypatch.setattr(similarity, "calculate_weighted_similarity", sim)
    monkeypatch.setattr(
        similarity,
        "calculate_similarities_batch",
        lambda ref, cands, weights=None: [(c, sim(ref, c)) for c in cands if c != ref],
    )


def test_recommendations_exclude_rated_and_similar_to_dislikes(fake_similarity):
    likes = [2, 4, 6, 8, 10]
    dislikes = [1, 3, 5, 7, 9]
    candidates = list(range(1, 30))

    result = similarity.get_recommendations(ratings(likes, dislikes), candidates, top_n=50)
    ids = [tid for tid, _ in result]

    assert ids, "expected recommendations"
    assert not set(ids) & set(likes)
    assert not set(ids) & set(dislikes)
    assert all(tid % 2 == 0 for tid in ids)  # odd ids are too similar to dislikes
    scores = [score for _, score in result]
    assert scores == sorted(scores, reverse=True)


def test_insufficient_ratings_returns_empty(fake_similarity):
    assert similarity.get_recommendations(ratings([2]), [4, 6]) == []


def test_match_percentile_ranks_against_all_compared():
    scores = [(1, 0.37), (2, 0.30), (3, 0.30), (4, 0.20)]
    assert similarity.match_percentile(scores, 0.37) == 75
    assert similarity.match_percentile(scores, 0.30) == 25
    assert similarity.match_percentile(scores, 0.20) == 0
    assert similarity.match_percentile([], 0.5) == 0


def test_match_percentile_caps_at_99():
    scores = [(i, i / 1000) for i in range(1000)]
    assert similarity.match_percentile(scores, 0.999) == 99


def test_aggregate_similarities_methods():
    sims = [0.9, 0.2, 0.1, 0.4]
    assert similarity.aggregate_similarities(sims, "mean") == pytest.approx(0.4)
    assert similarity.aggregate_similarities(sims, "max") == 0.9
    assert similarity.aggregate_similarities(sims, "top2") == pytest.approx(0.65)
    assert similarity.aggregate_similarities(sims, "top3") == pytest.approx(0.5)
    assert similarity.aggregate_similarities([], "top3") == 0.0
    with pytest.raises(ValueError):
        similarity.aggregate_similarities(sims, "median")


def test_diversify_gives_each_taste_a_share():
    def sim(a, b):
        return 0.9 if (a < 100) == (b < 100) else 0.05

    likes = [1, 2, 3, 101]
    scored = [(i, 1 - i / 1000) for i in range(4, 40)] + [(i, 0.5) for i in range(102, 140)]
    top = similarity.diversify_by_taste(scored, likes, 8, sim, threshold=0.5)
    assert len(top) == 8
    assert any(c > 100 for c, _ in top)  # the minority taste is represented
    assert sum(c < 100 for c, _ in top) > sum(c > 100 for c, _ in top)


def test_super_like_counts_three_times_and_as_a_like():
    from series_architect.recommender.constants import RATING_SUPER_LIKE, SUPER_LIKE_WEIGHT

    profile = similarity.build_user_profile([(1, RATING_SUPER_LIKE), (2, 1), (3, -1)])
    assert profile["liked_ids"].count(1) == SUPER_LIKE_WEIGHT == 3
    assert profile["liked_ids"].count(2) == 1 and profile["super_ids"] == [1]
    ratings = [(i, 1) for i in range(4)] + [(9, RATING_SUPER_LIKE)] + [(i, -1) for i in range(10, 15)]
    assert similarity.validate_user_ratings(ratings) == (True, None)
