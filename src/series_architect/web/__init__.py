"""Flask application factory."""

from __future__ import annotations

import logging
import secrets
from typing import Any

from flask import Flask

from series_architect.config import get_settings
from series_architect.logging_config import configure_logging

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

    from series_architect.web.routes import bp

    app.register_blueprint(bp)
    return app
