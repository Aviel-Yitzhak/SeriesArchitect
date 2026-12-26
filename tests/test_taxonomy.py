from series_architect.recommender import filters, taxonomy
from series_architect.recommender.taxonomy import main_genres, subgenres_from_keywords


def test_imdb_genres_resolve_the_merged_tmdb_genre():
    assert main_genres({10765, 18}, ["Fantasy", "Drama"], ()) == {"Fantasy", "Drama"}
    # IMDb keeps 3 genres; TMDB adds the one IMDb dropped
    assert main_genres({10765, 10759}, ["Action", "Adventure", "Drama"], {"space-sci-fi"}) == {
        "Action",
        "Adventure",
        "Drama",
        "Sci-Fi",
    }


def test_merged_tmdb_genre_resolves_from_subgenres():
    assert main_genres({10765}, [], {"space-sci-fi"}) == {"Sci-Fi"}
    assert main_genres({10765}, [], {"epic-fantasy"}) == {"Fantasy"}
    assert main_genres({10765}, [], ()) == {"Sci-Fi", "Fantasy"}
    assert main_genres({10759, 10766}, [], ()) == {"Action", "Adventure", "Drama", "Romance"}


def test_keyword_subgenres_keep_the_three_strongest():
    kws = ["police", "fbi", "nypd", "detective", "whodunit", "serial killer", "sitcom", "spy"]
    assert subgenres_from_keywords(kws) == {"police-procedural", "whodunit", "serial-killer"}
    assert len(subgenres_from_keywords(kws, limit=None)) == 5


def test_taxonomy_is_consistent():
    slugs = [s.slug for s in taxonomy.SUBGENRES]
    assert len(slugs) == len(set(slugs))
    for s in taxonomy.SUBGENRES:
        assert s.parent in taxonomy.MAIN_GENRES
        assert s.keywords and all(k == k.lower() for k in s.keywords)
        assert len(s.description) > 20


def test_filter_by_taxonomy_genre():
    query, params = filters.build_filter_query({"genre_names": ["Crime", "Sci-Fi"]})
    assert "series_tags" in query and "t.kind = 'genre'" in query
    assert params[:2] == ["Crime", "Sci-Fi"]


def test_filter_other_languages():
    query, params = filters.build_filter_query({"languages": ["he", "other"]})
    assert "s.original_language IN (%s)" in query
    assert "NOT IN (%s,%s,%s,%s)" in query
    assert params[:5] == ["he", "en", "he", "es", "ja"]
