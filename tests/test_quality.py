import pytest

from series_architect.etl.quality import bayesian_rating, is_low_binge, quality_score
from series_architect.recommender import quality


def test_bayesian_rating_pulls_small_samples_to_the_mean():
    assert bayesian_rating(9.4, 300, 7.5) < bayesian_rating(9.2, 2_000_000, 7.5)
    assert bayesian_rating(None, None, 7.5) is None


def test_quality_score_is_bounded_and_rewards_awards():
    assert quality_score(None, 0, 0) == 0.0
    assert quality_score(9.5, 100, 400) == 1.0
    assert quality_score(8.0, 3, 0) > quality_score(8.0, 0, 0)
    assert quality_score(8.0, 0, 4) == quality_score(8.0, 1, 0)  # a nomination counts a quarter


def test_low_binge_categories():
    assert is_low_binge({"Talk-Show", "Comedy"}, set(), set())
    assert is_low_binge(set(), {"kids-cartoon"}, set())
    assert is_low_binge({"Animation"}, set(), {10762})
    assert not is_low_binge({"Drama", "Crime"}, {"police-procedural"}, {18})


def test_prior_is_small_and_ordered(monkeypatch):
    quality.clear_cache()
    monkeypatch.setattr(quality, "language_weight", 0.0)
    quality._QUALITY_CACHE.update(
        {1: (1.0, False, 5, "en"), 2: (0.0, False, 0, "en"), 3: (0.0, True, 0, "en")}
    )
    assert quality.prior(1, 0.1, 0.15) == pytest.approx(1.1)
    assert quality.prior(2, 0.1, 0.15) == pytest.approx(1.0)
    assert quality.prior(3, 0.1, 0.15) == pytest.approx(0.85)
    assert quality.prior(99, 0.1, 0.15) == pytest.approx(1.0)  # unknown series: no prior
    quality.clear_cache()


def test_award_family_matches_categories_and_skips_minor_awards():
    from series_architect.etl.quality import award_family

    assert award_family("Primetime Emmy Award for Outstanding Drama Series") == "Emmy"
    assert award_family("Golden Globe Award for Best Television Series – Drama") == "Golden Globe"
    assert award_family("International Emmy Award for Best Drama Series") == "International Emmy"
    assert award_family("British Academy Television Award for Best Drama Series") == "BAFTA"
    assert award_family("Daytime Emmy Award for Outstanding Drama Series") is None
    assert award_family("Saturn Award for Best Network Television Series") is None


def test_award_shows_are_detected_but_scripted_series_are_not():
    from series_architect.etl.quality import is_award_show

    assert is_award_show("Golden Globe Awards", set(), set())
    assert is_award_show("AVN Awards", set(), {10764})
    assert is_award_show("Some Gala", {"award show"}, set())
    assert not is_award_show("The Awards Season", set(), {18})  # a drama with the word in its title
    assert not is_award_show("Breaking Bad", set(), {18, 80})


def test_language_relative_quality_lifts_the_best_of_a_small_language():
    quality.clear_cache()
    quality._QUALITY_CACHE.update(
        {
            1: (0.9, False, 3, "en"),
            2: (0.5, False, 0, "en"),
            3: (0.3, False, 0, "he"),
            4: (0.1, False, 0, "he"),
        }
    )
    assert quality.effective_quality(3, 0) == pytest.approx(0.3)
    assert quality.effective_quality(3, 0.5) == pytest.approx(0.65)  # best Hebrew show: percentile 1.0
    assert quality.effective_quality(1, 0.5) == pytest.approx(0.95)
    assert quality.effective_quality(4, 0.5) == pytest.approx(0.05)
    quality.clear_cache()


def test_rows_and_report_line_up():
    from series_architect.etl.quality import DB_FIELDS, ROW_FIELDS, build_row, report

    row = build_row(1, 8.5, 2000, 3, 1, 0.8, False, {"Emmy": 3}, True, "Golden Globe Awards", "en")
    assert len(row) == len(ROW_FIELDS)
    assert row[DB_FIELDS - 1] is True  # excluded is the last value sent to the database
    assert row[DB_FIELDS:] == ("Golden Globe Awards", "en")
    text = report([row, build_row(2, None, None, 0, 0, 0.0, True, None, False, "Bluey", "en")], 7.5)
    assert "Hidden award-show broadcasts (1)" in text and "Golden Globe Awards" in text
