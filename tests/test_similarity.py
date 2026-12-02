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
