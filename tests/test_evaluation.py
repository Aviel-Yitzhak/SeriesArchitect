import pytest

from series_architect.evaluation import harness
from series_architect.evaluation import metrics as m
from series_architect.evaluation.__main__ import main as cli_main

# ----- metrics -----


def test_rank_and_recall():
    ranked = [5, 3, 9, 1, 7]
    assert m.rank_of(ranked, 9) == 3
    assert m.rank_of(ranked, 42) is None
    assert m.recall_at_k(ranked, {3, 7, 42}, 2) == pytest.approx(1 / 3)
    assert m.recall_at_k(ranked, set(), 2) == 0.0
    assert m.hit_at_k(ranked, {7}, 4) == 0.0
    assert m.hit_at_k(ranked, {7}, 5) == 1.0


def test_reciprocal_rank_and_ndcg():
    ranked = [5, 3, 9]
    assert m.reciprocal_rank(ranked, {9, 3}) == pytest.approx(0.5)
    assert m.reciprocal_rank(ranked, {42}) == 0.0
    assert m.ndcg_at_k([1, 2, 3], {1, 2}, 3) == pytest.approx(1.0)
    assert m.ndcg_at_k([3, 1, 2], {1, 2}, 3) < 1.0
    assert m.ndcg_at_k([3, 4], {1}, 2) == 0.0


def test_avoid_genre_language_diversity():
    genres = {1: {18}, 2: {18}, 3: {35}, 4: {35, 16}}
    langs = {1: "en", 2: "he", 3: "he", 4: "he"}
    ranked = [1, 2, 3, 4]
    assert m.avoid_rate_at_k(ranked, {2, 3}, 4) == 0.5
    assert m.genre_match_at_k(ranked, genres, {35}, 4) == 0.5
    assert m.language_match_at_k(ranked, langs, "he", 4) == 0.75
    assert m.intra_list_diversity([1, 2], genres, 2) == 0.0
    assert m.intra_list_diversity([1, 3], genres, 2) == 1.0
    assert m.dominant_genres([{18, 80}, {18}, {35}], min_share=0.5) == {18}
    assert m.majority(["en", "he", "he", None]) == "he"


def test_popularity_percentiles():
    pct = m.popularity_percentiles({1: 10.0, 2: None, 3: 50.0})
    assert pct == {2: 0.0, 1: 0.5, 3: 1.0}


# ----- profiles -----


def test_shipped_profiles_are_valid():
    version, profiles = harness.load_profiles()
    assert version >= 1
    assert len(profiles) >= 10
    assert harness.validate_profiles(profiles) == []


def test_validate_profiles_catches_problems():
    bad = harness.Profile(
        id="bad",
        description="",
        likes=(1, 2, 3, 4, 5),  # one too few for leave-one-out
        dislikes=(6, 7, 8, 9, 10),
        relevant=(1, 11),  # 1 is also liked
        avoid=(12,),
    )
    errors = harness.validate_profiles([bad], catalog_ids=set(range(1, 12)))
    text = "\n".join(errors)
    assert "leave-one-out" in text
    assert "[1] in both likes and relevant" in text
    assert "not in catalog: [12]" in text


def test_profile_ratings_never_send_anchors():
    p = harness.Profile("p", "", likes=(1, 2), dislikes=(3,), relevant=(4,), avoid=(5,))
    assert p.ratings() == [(1, 1, False), (2, 1, False), (3, -1, False)]
    assert p.ratings(drop=1) == [(2, 1, False), (3, -1, False)]


def test_cli_validate():
    assert cli_main(["validate"]) == 0


# ----- harness end to end, with a fake engine -----


@pytest.fixture
def tiny_world(monkeypatch):
    catalog = harness.Catalog()
    for tid in range(1, 21):
        catalog.title[tid] = f"S{tid}"
        catalog.language[tid] = "en" if tid % 2 else "he"
        catalog.popularity[tid] = float(tid)
        catalog.genres[tid] = {18} if tid <= 10 else {35}
        catalog.keyword_count[tid] = 1

    def fake_rank(ratings, catalog_size):
        rated = {tid for tid, _, _ in ratings}
        ranked = [tid for tid in range(1, 21) if tid not in rated]
        return ranked, [1.0 - i / 100 for i in range(len(ranked))]

    monkeypatch.setattr(harness, "rank_profile", fake_rank)
    monkeypatch.setattr(harness, "FEATURE_FUNCS", {"genres": lambda a, b: 0.5})
    profile = harness.Profile(
        id="tiny",
        description="tiny",
        likes=(1, 3, 5, 7, 9, 11),
        dislikes=(2, 4, 6, 8, 10),
        relevant=(12, 20),
        avoid=(13,),
    )
    return catalog, profile


def test_evaluate_profile_and_report(tiny_world, tmp_path):
    catalog, profile = tiny_world
    result = harness.evaluate_profile(profile, catalog, k=3)

    assert [t["tmdb_id"] for t in result["top"]] == [12, 13, 14]
    assert result["metrics"]["recall@k"] == 0.5
    assert result["metrics"]["avoid@k"] == pytest.approx(1 / 3)
    assert result["metrics"]["mrr"] == 1.0
    assert result["relevant_ranks"] == {"12": 1, "20": 9}
    assert result["metrics"]["excluded_by_dislikes"] == 0
    # A held-out like is ranked again once it is no longer "rated".
    assert set(result["loo_ranks"]) == {str(i) for i in profile.likes}
    assert all(r is not None for r in result["loo_ranks"].values())
    assert result["features"]["genres"]["mean_similarity"] == 0.5

    full = {
        "schema_version": harness.SCHEMA_VERSION,
        "label": "unit test",
        "created_at": "2026-01-01T00:00:00+00:00",
        "duration_s": 0.0,
        "git": {"commit": "abc", "branch": "x", "dirty": False},
        "profiles_version": 1,
        "config": harness.config_snapshot(3),
        "catalog": catalog.fingerprint(),
        "aggregate": harness.aggregate([result], catalog, 3),
        "profiles": [result],
    }
    json_path, md_path = harness.write_results(full, tmp_path)
    assert json_path.name == "2026-01-01-unit-test.json"
    assert "| tiny |" in md_path.read_text(encoding="utf-8")

    better = {
        **full,
        "label": "better",
        "aggregate": {**full["aggregate"], "mean": dict(full["aggregate"]["mean"])},
    }
    better["aggregate"]["mean"]["recall@k"] = 0.9
    better["aggregate"]["mean"]["avoid@k"] = 0.5
    report = harness.compare(full, better)
    assert "recall@k" in report and "better" in report
    assert "WORSE" in report  # avoid@k went up
