"""
Automated background task scheduler for DamData pipelines:
- Runs CEIDG, KRS, and VAT Whitelist synchronizations periodically.
- Resilient loop with error handling, Sentry Crons heartbeat monitoring, and structured logging.
"""

import os
import time
from datetime import datetime, timedelta

from dotenv import load_dotenv

from clients.monitoring import init_sentry
from db.deduplicate import DataIntegrityManager
from pipelines.ceidg_pipeline import CeidgPipeline
from pipelines.krs_pipeline import KrsPipeline
from pipelines.vat_enricher import VatEnricher

load_dotenv()

# Configuration from environment variables
CEIDG_INTERVAL_HOURS = int(os.getenv("CEIDG_INTERVAL_HOURS", "6"))
KRS_INTERVAL_HOURS = int(os.getenv("KRS_INTERVAL_HOURS", "2"))
VAT_INTERVAL_HOURS = int(os.getenv("VAT_INTERVAL_HOURS", "12"))
RUN_ON_STARTUP = os.getenv("RUN_ON_STARTUP", "true").lower() in ("true", "1", "yes")
SENTRY_CRON_SLUG = os.getenv("SENTRY_CRON_SLUG", "damdata-scheduler")


def capture_cron_checkin(monitor_slug: str, status: str, check_in_id: str | None = None) -> str | None:
    """Safely records Sentry Crons heartbeat check-in with auto-provisioning config."""
    try:
        from sentry_sdk.crons import capture_checkin

        monitor_config = {
            "schedule": {"type": "interval", "value": KRS_INTERVAL_HOURS, "unit": "hour"},
            "checkin_margin": 30,
            "max_runtime": 60,
        }
        return capture_checkin(
            monitor_slug=monitor_slug,
            status=status,
            check_in_id=check_in_id,
            monitor_config=monitor_config if not check_in_id else None,
        )
    except Exception:
        return None


def safe_run(task_name: str, task_fn, monitor_slug: str | None = SENTRY_CRON_SLUG):
    """Executes a pipeline function safely, capturing exceptions and reporting Sentry Crons heartbeats."""
    print(f"\n⏰ [{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Starting scheduled task: {task_name}")
    check_in_id = capture_cron_checkin(monitor_slug, status="in_progress") if monitor_slug else None

    try:
        task_fn()
        if monitor_slug and check_in_id:
            capture_cron_checkin(monitor_slug, status="ok", check_in_id=check_in_id)
        print(f"✅ [{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Completed task: {task_name}")
    except Exception as e:
        if monitor_slug and check_in_id:
            capture_cron_checkin(monitor_slug, status="error", check_in_id=check_in_id)
        print(f"❌ [{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Error in task {task_name}: {e}")
        try:
            import sentry_sdk

            with sentry_sdk.push_scope() as scope:
                scope.set_tag("task_name", task_name)
                sentry_sdk.capture_exception(e)
        except Exception:
            pass


def main():
    print("🚀 === DAMDATA AUTOMATED PIPELINE SCHEDULER STARTED ===")
    print(f"⚙️ Intervals: CEIDG={CEIDG_INTERVAL_HOURS}h | KRS={KRS_INTERVAL_HOURS}h | VAT={VAT_INTERVAL_HOURS}h")
    print(f"⚙️ Sentry Crons Monitor: {SENTRY_CRON_SLUG}")
    print(f"⚙️ Run on startup: {RUN_ON_STARTUP}")

    # Initialize Sentry error tracking if SENTRY_DSN is configured
    init_sentry()

    ceidg_pipeline = CeidgPipeline()
    krs_pipeline = KrsPipeline()
    vat_enricher = VatEnricher()
    integrity_mgr = DataIntegrityManager()

    last_ceidg_run = datetime.min
    last_krs_run = datetime.min
    last_vat_run = datetime.min
    last_audit_run = datetime.min

    if RUN_ON_STARTUP:
        print("\n⚡ Running initial startup synchronizations...")
        safe_run("KRS Incremental Sync", lambda: krs_pipeline.run_sync(limit=100))
        safe_run("CEIDG Incremental Sync", lambda: ceidg_pipeline.run_sync(page_size=25, max_pages=4))
        safe_run("VAT Whitelist Enrichment", lambda: vat_enricher.run_enrichment(limit=50))
        safe_run("Deduplication Audit", lambda: integrity_mgr.scan_and_report())

        now = datetime.now()
        last_ceidg_run = now
        last_krs_run = now
        last_vat_run = now
        last_audit_run = now

    print("\n⏳ Entering scheduled polling loop (checking every 60 seconds)...")

    while True:
        now = datetime.now()

        # 1. KRS Sync Check
        if now - last_krs_run >= timedelta(hours=KRS_INTERVAL_HOURS):
            safe_run("KRS Incremental Sync", lambda: krs_pipeline.run_sync())
            last_krs_run = datetime.now()

        # 2. CEIDG Sync Check
        if now - last_ceidg_run >= timedelta(hours=CEIDG_INTERVAL_HOURS):
            safe_run("CEIDG Incremental Sync", lambda: ceidg_pipeline.run_sync())
            last_ceidg_run = datetime.now()

        # 3. VAT Enrichment Check
        if now - last_vat_run >= timedelta(hours=VAT_INTERVAL_HOURS):
            safe_run("VAT Whitelist Enrichment", lambda: vat_enricher.run_enrichment())
            last_vat_run = datetime.now()

        # 4. Weekly Audit Check
        if now - last_audit_run >= timedelta(days=7):
            safe_run("Deduplication Audit", lambda: integrity_mgr.scan_and_report())
            last_audit_run = datetime.now()

        time.sleep(60)


if __name__ == "__main__":
    main()
