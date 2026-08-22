"""
Sentry Monitoring and Error Tracking Module.
Safely initializes Sentry SDK if SENTRY_DSN is configured in environment variables.
"""

import os
from typing import Any

from dotenv import load_dotenv

load_dotenv()


def init_sentry() -> bool:
    """
    Initializes Sentry error tracking if SENTRY_DSN is set.
    Returns True if Sentry is active, False otherwise.
    """
    sentry_dsn = os.getenv("SENTRY_DSN")
    if not sentry_dsn:
        return False

    try:
        import sentry_sdk

        environment = os.getenv("ENVIRONMENT", "production")
        traces_rate = float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.2"))

        sentry_sdk.init(
            dsn=sentry_dsn,
            environment=environment,
            traces_sample_rate=traces_rate,
            enable_logs=True,
            send_default_pii=False,
        )
        print(f"📡 [Sentry] Error tracking active (Environment: {environment})")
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
