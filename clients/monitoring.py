"""
Sentry Monitoring and Error Tracking Module.
Safely initializes Sentry SDK if SENTRY_DSN is configured in environment variables.
"""

import os
from typing import Any

from dotenv import load_dotenv

load_dotenv()


def _traces_sampler(sampling_context: dict[str, Any]) -> float:
    """
    Intelligent transaction sampler to protect Free Tier quota (10k transactions/month):
    - Completely ignores health checks, docs, and favicon requests (0.0 sample rate).
    - Samples regular business API endpoints and background pipelines at 10%.
    """
    wsgi_environ = sampling_context.get("wsgi_environ") or {}
    asgi_scope = sampling_context.get("asgi_scope") or {}
    path = asgi_scope.get("path") or wsgi_environ.get("PATH_INFO") or ""

    # 1. Zero sampling for high-frequency health probes, status checks and docs
    if path in ("/health", "/docs", "/redoc", "/openapi.json", "/favicon.ico", "/robots.txt"):
        return 0.0

    # 2. Sample regular business API endpoints and pipeline jobs
    default_rate = float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.1"))
    return default_rate


def _before_send(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    """
    Filters out noise and sanitizes sensitive data before sending events to Sentry:
    - Drops asyncio cancellation / client disconnect errors.
    - Sanitizes authorization headers and secret tokens.
    """
    if "exc_info" in hint:
        _exc_type, exc_value, _ = hint["exc_info"]
        exc_name = getattr(_exc_type, "__name__", "")

        # Ignore client disconnects and harmless cancellation errors
        if exc_name in ("CancelledError", "ClientDisconnect", "ConnectionResetError"):
            return None

    # Sanitize sensitive headers if present in request data
    request_data = event.get("request", {})
    headers = request_data.get("headers", {})
    for secret_header in ("x-api-key", "authorization", "cookie", "set-cookie"):
        if secret_header in headers:
            headers[secret_header] = "[FILTERED]"

    return event


def init_sentry() -> bool:
    """
    Initializes Sentry error tracking and performance monitoring with smart quota protection.
    Returns True if Sentry is active, False otherwise.
    """
    sentry_dsn = os.getenv("SENTRY_DSN")
    if not sentry_dsn:
        return False

    try:
        import sentry_sdk

        environment = os.getenv("ENVIRONMENT", "production")

        sentry_sdk.init(
            dsn=sentry_dsn,
            environment=environment,
            traces_sampler=_traces_sampler,
            before_send=_before_send,
            enable_logs=True,
            send_default_pii=False,
        )
        print(f"📡 [Sentry] Backend error tracking active (Environment: {environment})")
        return True
    except Exception as e:
        print(f"⚠️ [Sentry] Failed to initialize Sentry: {e}")
        return False


def capture_critical_api_error(source: str, status_code: int, details: Any):
    """
    Captures upstream government API failures (429 Rate Limits or 5xx Server Errors) in Sentry.
    """
    sentry_dsn = os.getenv("SENTRY_DSN")
    if not sentry_dsn:
        return

    try:
        import sentry_sdk

        with sentry_sdk.push_scope() as scope:
            scope.set_tag("source", source)
            scope.set_tag("http_status", str(status_code))
            scope.set_context("api_error_details", {"details": str(details)})

            level = "error" if status_code >= 500 else "warning"
            sentry_sdk.capture_message(
                f"[{source}] Upstream API returned HTTP {status_code}",
                level=level,
            )
    except Exception:
        pass


def capture_sync_item_warning(source: str, item_id: str, error: Any):
    """
    Captures a warning in Sentry when an entity fails upstream register retrieval.
    """
    sentry_dsn = os.getenv("SENTRY_DSN")
    if not sentry_dsn:
        return

    try:
        import sentry_sdk

        with sentry_sdk.push_scope() as scope:
            scope.set_tag("source", source)
            scope.set_tag("item_id", str(item_id))
            scope.set_context("sync_failure_details", {"item_id": str(item_id), "error": str(error)})
            sentry_sdk.capture_message(
                f"[{source}] Failed to fetch entity {item_id}: {error}",
                level="warning",
            )
    except Exception:
        pass
