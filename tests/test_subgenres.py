from series_architect.recommender import features, subgenres
from series_architect.recommender.constants import TOP_KEYWORDS_COUNT
from series_architect.recommender.subgenres import (
    FANTASY,
    SCI_FI_FANTASY_GENRE_ID,
    SCIFI,
    SUPERHERO,
    expand_genres,
    subgenres_from_keywords,
)

DRAMA = 18


def test_subgenres_from_keywords():
    assert subgenres_from_keywords(["Dragon", "kingdom", "intrigue"]) == {FANTASY}
    assert subgenres_from_keywords(["superhero", "time travel"]) == {SUPERHERO, SCIFI}
    assert subgenres_from_keywords(["friendship", "adventure"]) == set()


def test_expand_genres_replaces_merged_genre_only_when_known():
    assert expand_genres({SCI_FI_FANTASY_GENRE_ID, DRAMA}, {FANTASY}) == {FANTASY, DRAMA}
    assert expand_genres({SCI_FI_FANTASY_GENRE_ID, DRAMA}, set()) == {SCI_FI_FANTASY_GENRE_ID, DRAMA}
    assert expand_genres({DRAMA}, {FANTASY}) == {DRAMA}


def test_fantasy_and_scifi_no_longer_match_on_genre(monkeypatch):
    features.clear_cache()
    for tid, subs in ((1, {FANTASY}), (2, {SCIFI}), (3, {FANTASY})):
        features._GENRES_CACHE[tid] = {SCI_FI_FANTASY_GENRE_ID, DRAMA}
        features._SUBGENRES_CACHE[tid] = subs
        features._KEYWORDS_CACHE[(tid, TOP_KEYWORDS_COUNT)] = set()
        features._KEYWORDS_ALL[tid] = set()
    monkeypatch.setattr(features, "taxonomy_enabled", False)
    monkeypatch.setattr(features, "subgenres_enabled", True)
    assert features.calculate_genres_similarity(1, 3) == 1.0
    assert features.calculate_genres_similarity(1, 2) == 1 / 3
    monkeypatch.setattr(features, "subgenres_enabled", False)
    assert features.calculate_genres_similarity(1, 2) == 1.0
    features.clear_cache()


def test_keyword_lists_are_lower_case_and_disjoint():
    seen = set()
    for words in subgenres.SUBGENRE_KEYWORDS.values():
        assert all(w == w.lower() for w in words)
        assert not (seen & words)
        seen |= words
