from series_architect.recommender.constants import MAX_CANDIDATES
from series_architect.recommender.filters import build_filter_query


def test_no_filters_selects_everything_with_limit():
    query, params = build_filter_query({})
    assert "WHERE" not in query
    assert query.endswith("LIMIT %s")
    assert params == [MAX_CANDIDATES]


def test_languages_and_status_are_parameterized():
    query, params = build_filter_query({"languages": ["en", "he"], "status": ["Ended"]})
    assert "s.original_language IN (%s,%s)" in query
    assert "s.status IN (%s)" in query
    assert " AND " in query
    assert params == ["en", "he", "Ended", MAX_CANDIDATES]


def test_genres_add_join():
    query, params = build_filter_query({"genres": [18, 80]})
    assert "JOIN series_genres sg" in query
    assert "sg.genre_id IN (%s,%s)" in query
    assert params == [18, 80, MAX_CANDIDATES]


def test_each_decade_adds_six_params():
    query, params = build_filter_query({"decades": [1990, 2010]})
    assert query.count("EXTRACT(YEAR FROM s.first_air_date) >= %s") == 2
    assert params[:6] == [1990, 2000, 1990, 2000, 2000, 1990]
    assert len(params) == 13


def test_values_never_interpolated_into_sql():
    query, _ = build_filter_query({"languages": ["en'; DROP TABLE series; --"]})
    assert "DROP" not in query
