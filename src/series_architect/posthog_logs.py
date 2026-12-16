"""PostHog log export over OTLP.

Only the dedicated ``series_architect.posthog`` logger is exported. The app's other loggers are
untouched. To export them too, add one line after ``setup_posthog_logs`` runs:
``logging.getLogger().addHandler(<the LoggingHandler attached below>)``.
"""

from __future__ import annotations

import atexit
import logging

EXPORT_LOGGER_NAME = "series_architect.posthog"

_logger = logging.getLogger(__name__)


def get_export_logger() -> logging.Logger:
    """Logger whose records are exported to PostHog Logs (a no-op export when not configured)."""
    return logging.getLogger(EXPORT_LOGGER_NAME)


def setup_posthog_logs(token: str | None, host: str) -> bool:
    """Attach an OTLP exporter to the dedicated logger. Never raises and never blocks boot."""
    token = (token or "").strip()
    if not token:
        return False

    export_logger = get_export_logger()
    if any(getattr(h, "_posthog_log_handler", False) for h in export_logger.handlers):
        return True  # already configured

    try:
        from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
        from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
        from opentelemetry.sdk.resources import Resource

        provider = LoggerProvider(resource=Resource.create({"service.name": "series-architect"}))
        exporter = OTLPLogExporter(
            endpoint=f"{host.rstrip('/')}/i/v1/logs",
            headers={"Authorization": f"Bearer {token}"},
        )
        # The batch processor exports on a background thread, so emitting never waits on PostHog.
        provider.add_log_record_processor(BatchLogRecordProcessor(exporter))

        handler = LoggingHandler(level=logging.INFO, logger_provider=provider)
        handler._posthog_log_handler = True  # type: ignore[attr-defined]
        export_logger.addHandler(handler)
        export_logger.setLevel(logging.INFO)
        # Flush queued logs only at shutdown.
        atexit.register(provider.shutdown)
    except Exception:
        _logger.warning("PostHog log export could not be configured", exc_info=True)
        return False
    return True
