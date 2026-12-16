"""Flask application factory."""

from __future__ import annotations

import atexit
import logging
import secrets
from typing import Any

from flask import Flask
from posthog import Posthog
from posthog.integrations.flask import PosthogFlaskIntegration

from series_architect.config import get_settings
from series_architect.logging_config import configure_logging
from series_architect.posthog_logs import get_export_logger, setup_posthog_logs

logger = logging.getLogger(__name__)


def create_app(overrides: dict[str, Any] | None = None) -> Flask:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = Flask(__name__)

    if settings.secret_key:
        app.secret_key = settings.secret_key.get_secret_value()
    else:
        # Sessions won't survive a restart, but nothing can forge them either.
        logger.warning("SECRET_KEY is not set; using a random key for this process")
        app.secret_key = secrets.token_hex(32)

    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if overrides:
        app.config.update(overrides)

    # Build the PostHog client once, before blueprint registration. Without a token, analytics
    # stay off (app.extensions["posthog"] is None) instead of passing an empty key to the SDK.
    token = (settings.posthog_project_token or "").strip()
    if token:
        posthog_client = Posthog(
            token,
            host=settings.posthog_host,
            enable_exception_autocapture=True,
            debug=bool(app.debug),
        )
        # Single global error boundary: reports unhandled route exceptions to PostHog.
        PosthogFlaskIntegration(app, client=posthog_client, capture_exceptions=True)
        atexit.register(posthog_client.shutdown)
        app.extensions["posthog"] = posthog_client
        # Export only the dedicated PostHog logger; existing app loggers are not exported.
        if setup_posthog_logs(token, settings.posthog_host):
            get_export_logger().info("series_architect_app_started", extra={"debug": bool(app.debug)})
    else:
        app.extensions["posthog"] = None
        if app.debug or settings.log_level.upper() == "DEBUG":
            logger.warning(
                "POSTHOG_PROJECT_TOKEN variable required by PostHog is missing or un-configured, "
                "this causes events to be silently missed. This error stops appearing once "
                "POSTHOG_PROJECT_TOKEN is configured"
            )

    from series_architect.web.routes import bp

    app.register_blueprint(bp)

    @app.context_processor
    def inject_analytics() -> dict[str, Any]:
        # The PostHog project key is public by design (it ships to every browser).
        return {
            "posthog_key": (settings.posthog_project_token or "").strip(),
            "posthog_host": settings.posthog_host,
        }

    return app
