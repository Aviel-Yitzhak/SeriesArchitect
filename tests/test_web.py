import pytest

from series_architect.web import routes


def test_rate_page_renders_genres(client):
    response = client.get("/rate")
    assert response.status_code == 200
    assert b"Sci-Fi &amp; Fantasy" in response.data


def test_landing_shows_catalog_size(client, monkeypatch):
    monkeypatch.setattr(routes.db, "fetch_all", lambda q: [(1234,)])
    response = client.get("/")
    assert response.status_code == 200
    assert b"1,234 series" in response.data
    assert b'href="/rate"' in response.data


def test_landing_survives_database_errors(client, monkeypatch):
    def boom(q):
        raise RuntimeError("down")

    monkeypatch.setattr(routes.db, "fetch_all", boom)
    response = client.get("/")
    assert response.status_code == 200
    assert b"Hundreds of series" in response.data


def test_parse_filters_expands_genre_categories():
    filters = routes.parse_filters(
        {"languages": ["en"], "genres": ["Drama", "Unknown"], "decades": [2010, "bad"]}
    )
    assert filters == {"languages": ["en"], "genres": [18, 10766], "decades": [2010]}


def test_parse_filters_empty():
    assert routes.parse_filters({}) == {}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"1396": 1, "1668": -1}, {"1396": 1, "1668": -1}),
        ({"1396": 3}, None),
        ({"abc": 1}, None),
        ({"1396": True}, None),
        (["1396"], None),
        (None, None),
    ],
)
def test_parse_ratings(raw, expected):
    assert routes.parse_ratings(raw) == expected


def test_get_series_returns_rows(client, monkeypatch):
    monkeypatch.setattr(routes.filter_engine, "apply_filters", lambda f: [1, 2])
    monkeypatch.setattr(
        routes.db, "fetch_all", lambda q, p: [(1, "Dark", "/p.jpg", "de"), (2, None, None, "en")]
    )
    data = client.post("/api/get-series", json={}).get_json()
    assert data["series"] == [
        {"tmdb_id": 1, "title": "Dark", "poster": "https://image.tmdb.org/t/p/w500/p.jpg", "language": "de"},
        {"tmdb_id": 2, "title": "No Title", "poster": None, "language": "en"},
    ]


def test_get_series_hides_internal_errors(client, monkeypatch):
    def boom(filters):
        raise RuntimeError("password=hunter2")

    monkeypatch.setattr(routes.filter_engine, "apply_filters", boom)
    response = client.post("/api/get-series", json={})
    assert response.status_code == 500
    assert b"hunter2" not in response.data


def test_save_ratings_rejects_bad_payload(client):
    assert client.post("/api/save-ratings", json={"ratings": {"x": 5}}).status_code == 400


def test_recommendations_flow_uses_session(client, monkeypatch):
    captured = {}

    def fake_recommend(user_ratings, top_n):
        captured["ratings"] = user_ratings
        return [{"tmdb_id": 99}]

    monkeypatch.setattr(routes.service, "get_recommendations", fake_recommend)

    assert client.post("/api/get-recommendations").status_code == 400
    client.post("/api/save-ratings", json={"ratings": {"1396": 1, "1668": -1}})
    data = client.post("/api/get-recommendations").get_json()

    assert data["recommendations"] == [{"tmdb_id": 99}]
    assert sorted(captured["ratings"]) == [(1396, 1, False), (1668, -1, False)]


def test_health_ok(client, monkeypatch):
    monkeypatch.setattr(routes.db, "fetch_all", lambda q: [(250,)])
    response = client.get("/health")
    assert response.status_code == 200
    assert response.get_json()["catalog_size"] == 250


def test_health_empty_catalog_is_unhealthy(client, monkeypatch):
    monkeypatch.setattr(routes.db, "fetch_all", lambda q: [(0,)])
    response = client.get("/health")
    assert response.status_code == 503
    assert response.get_json()["status"] == "degraded"


def test_health_database_down_hides_details(client, monkeypatch):
    def boom(q):
        raise RuntimeError("password=hunter2")

    monkeypatch.setattr(routes.db, "fetch_all", boom)
    response = client.get("/health")
    assert response.status_code == 503
    assert b"hunter2" not in response.data


def test_series_details_returns_display_fields(client, monkeypatch):
    fake = [{"tmdb_id": 7, "title_en": "Silo", "score": 0.0, "match_percentile": None, "genres": ["Drama"]}]
    monkeypatch.setattr(routes.service, "enrich_recommendations", lambda rows: fake)
    data = client.get("/api/series/7").get_json()["series"]
    assert data["title_en"] == "Silo"
    assert "score" not in data and "match_percentile" not in data


def test_series_details_not_found(client, monkeypatch):
    monkeypatch.setattr(routes.service, "enrich_recommendations", lambda rows: [])
    assert client.get("/api/series/999").status_code == 404


def test_how_it_works_links_back_to_landing(client):
    html = client.get("/how-it-works").data
    assert b"How it works" in html
    assert b'href="/"' in html


def test_old_picks_url_redirects(client):
    response = client.get("/screen-3")
    assert response.status_code == 301
    assert response.headers["Location"].endswith("/picks")


def test_parse_filters_uses_taxonomy_genres_when_available(monkeypatch):
    monkeypatch.setattr(routes.service, "available_genres", lambda: ["Crime", "Sci-Fi"])
    filters = routes.parse_filters({"genres": ["Sci-Fi", "Drama"]})
    assert filters == {"genre_names": ["Sci-Fi"]}


def test_rate_page_lists_taxonomy_genres(client, monkeypatch):
    monkeypatch.setattr(routes.service, "available_genres", lambda: ["Fantasy", "Sci-Fi"])
    response = client.get("/rate")
    assert b">Fantasy<" in response.data
    assert b"Sci-Fi &amp; Fantasy" not in response.data


def test_landing_shows_the_hero_series_in_order(client, monkeypatch):
    def fake(query, params=None):
        if "COUNT" in query:
            return [(794,)]
        return [(1438, "/wire.jpg"), (1399, "/got.jpg")]

    monkeypatch.setattr(routes.db, "fetch_all", fake)
    html = client.get("/").data.decode()
    assert html.index("/got.jpg") < html.index("/wire.jpg")
    assert html.count('class="poster"') == 6


def test_privacy_page(client):
    response = client.get("/privacy")
    assert response.status_code == 200
    assert b"PostHog" in response.data and b"session cookie" in response.data


def test_parse_ratings_accepts_super_likes():
    assert routes.parse_ratings({"1": 2, "2": 1, "3": -1}) == {"1": 2, "2": 1, "3": -1}
    assert routes.parse_ratings({"1": 3}) is None
