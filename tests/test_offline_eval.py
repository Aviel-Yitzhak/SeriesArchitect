"""Offline evaluation metrics on a tiny synthetic catalog (no DB, no TMDB)."""

from series_architect.evaluation import offline


class FakeSim:
    """Two taste clusters: ids 1-30 and 101-130; similar within, not across."""

    def __call__(self, a, b):
        same = (a < 100) == (b < 100)
        return 0.9 - abs(a - b) * 0.001 if same else 0.05


def test_metrics_reward_finding_targets():
    catalog = list(range(1, 31)) + list(range(101, 131))
    profiles = [{"kind": "single", "seeds": [1], "likes": [1, 2, 3], "targets": [[4, 5]]}]
    res = offline.evaluate(profiles, catalog, FakeSim(), "mean")
    assert res["recall@15"] == 1.0
    assert res["hit@15"] == 1.0
    assert 0 < res["ndcg@15"] <= 1


def test_topk_keeps_both_tastes_in_mixed_profiles():
    catalog = list(range(1, 31)) + list(range(101, 131))
    profile = {"kind": "mixed", "seeds": [1, 101], "likes": [1, 2, 101], "targets": [[3, 4], [102, 103]]}
    mean = offline.evaluate([profile], catalog, FakeSim(), "mean")
    top1 = offline.evaluate([profile], catalog, FakeSim(), "max")
    assert top1["mixed balance"] == 1.0
    assert top1["recall@15 mixed"] >= mean["recall@15 mixed"]


def test_markdown_table_has_a_column_per_variant():
    table = offline.to_markdown([{"variant": "mean", "x": 1}, {"variant": "top3", "x": 2}])
    assert "| metric | mean | top3 |" in table
