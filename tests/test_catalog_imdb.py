import gzip

from series_architect.etl import catalog
from series_architect.etl.imdb import most_voted_series


def _gz(path, text):
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(text)


def test_most_voted_series_keeps_tv_and_drops_adult(tmp_path):
    basics = tmp_path / "b.tsv.gz"
    ratings = tmp_path / "r.tsv.gz"
    header = "tconst\ttitleType\tprimaryTitle\toriginalTitle\tisAdult\tstartYear\tendYear\truntime\tgenres\n"
    _gz(
        basics,
        header
        + "tt1\ttvSeries\tMr. Robot\tMr. Robot\t0\t2015\t2019\t49\tCrime,Drama\n"
        + "tt2\tmovie\tA Film\tA Film\t0\t2015\t\\N\t90\tDrama\n"
        + "tt3\ttvMiniSeries\tChernobyl\tChernobyl\t0\t2019\t2019\t60\tDrama\n"
        + "tt4\ttvSeries\tAdult Show\tAdult Show\t1\t2010\t\\N\t30\tAdult\n",
    )
    _gz(
        ratings,
        "tconst\taverageRating\tnumVotes\ntt1\t8.5\t480000\ntt2\t7\t900000\ntt3\t9.3\t1000000\ntt4\t5\t9000\n",
    )
    assert [r[1] for r in most_voted_series(str(basics), str(ratings))] == ["Chernobyl", "Mr. Robot"]


def test_add_imdb_adds_only_missing(monkeypatch):
    monkeypatch.setattr(
        catalog, "most_voted_series", lambda b, r: [("tt1", "Mr. Robot", 1, "2015"), ("tt2", "Old", 1, "")]
    )
    monkeypatch.setattr(catalog, "API_DELAY_SECONDS", 0)

    def fake_fetch_all(query, params=None):
        return [("tt2",)] if "imdb_id" in query else [(10,)]

    executed = []
    monkeypatch.setattr(catalog.db, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(catalog.db, "execute", lambda q, p=None: executed.append(p))
    monkeypatch.setattr(catalog, "find_tmdb_tv_id", lambda imdb: 62560)
    monkeypatch.setattr(catalog, "fetch_raw_data", lambda tid: {"tmdb_id": tid, "title_en": "Mr. Robot"})
    monkeypatch.setattr(catalog, "_safe_save", lambda data: True)
    assert catalog.add_imdb_most_voted("b", "r", top=10) == 1
    assert executed == [("tt1", 62560)]


def test_repair_active_scope_uses_the_active_query(monkeypatch):
    queries, saved = [], []
    monkeypatch.setattr(catalog, "fetch_all", lambda q, p=None: queries.append(q) or [(1,), (2,)])
    monkeypatch.setattr(catalog, "fetch_raw_data", lambda tid: {"tmdb_id": tid})
    monkeypatch.setattr(catalog, "_safe_save", lambda data: saved.append(data["tmdb_id"]) or True)
    monkeypatch.setattr(catalog, "API_DELAY_SECONDS", 0)
    catalog.run_maintenance_repair(scope="active")
    assert "last_air_date" in queries[0] and sorted(saved) == [1, 2]
