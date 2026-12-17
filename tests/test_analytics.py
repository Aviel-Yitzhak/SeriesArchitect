"""PostHog browser snippet is rendered only when a project token is configured."""


def test_analytics_disabled_without_key(client):
    html = client.get("/rate").data
    assert b"window.track" in html  # no-op helper always present
    assert b"posthog.init" not in html


def test_analytics_enabled_with_key(monkeypatch):
    from series_architect import config
    from series_architect.web import create_app

    monkeypatch.setenv("POSTHOG_PROJECT_TOKEN", "phc_test123")
    config.get_settings.cache_clear()
    try:
        app = create_app({"TESTING": True})
        html = app.test_client().get("/screen-3").data
        assert b"posthog.init" in html
        assert b"phc_test123" in html
        assert b"disable_session_recording: true" in html
    finally:
        config.get_settings.cache_clear()
