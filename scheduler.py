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
SYNC_INTERVAL_MINUTES = int(os.getenv("SYNC_INTERVAL_MINUTES", "15"))
CEIDG_PAGE_SIZE = int(os.getenv("CEIDG_PAGE_SIZE", "25"))
CEIDG_MAX_PAGES = int(os.getenv("CEIDG_MAX_PAGES", "4"))
KRS_BATCH_LIMIT = int(os.getenv("KRS_BATCH_LIMIT", "100"))
VAT_BATCH_LIMIT = int(os.getenv("VAT_BATCH_LIMIT", "60"))
RUN_ON_STARTUP = os.getenv("RUN_ON_STARTUP", "true").lower() in ("true", "1", "yes")
SENTRY_CRON_SLUG = os.getenv("SENTRY_CRON_SLUG", "damdata-scheduler")


def capture_cron_checkin(monitor_slug: str, status: str, check_in_id: str | None = None) -> str | None:
    """Safely records Sentry Crons heartbeat check-in with auto-provisioning config."""
    try:
        from sentry_sdk.crons import capture_checkin

        monitor_config = {
            "schedule": {"type": "interval", "value": SYNC_INTERVAL_MINUTES, "unit": "minute"},
            "checkin_margin": 10,
            "max_runtime": 10,
            "failure_issue_threshold": 2,
            "recovery_threshold": 1,
        }
        return capture_checkin(
            monitor_slug=monitor_slug,
            status=status,
            check_in_id=check_in_id,
            monitor_config=monitor_config if not check_in_id else None,
        )
    except Exception:
        return None


def safe_run(task_name: str, task_fn):
    """Executes a single pipeline task safely, capturing exceptions and reporting to Sentry."""
    print(f"\n⏰ [{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Starting task: {task_name}")
    try:
        task_fn()
        print(f"✅ [{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Completed task: {task_name}")
    except Exception as e:
        print(f"❌ [{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Error in task {task_name}: {e}")
        try:
            import sentry_sdk

            with sentry_sdk.push_scope() as scope:
                scope.set_tag("task_name", task_name)
                sentry_sdk.capture_exception(e)
        except Exception:
            pass


def run_trial_lifecycle_checks():
    """Checks for expiring and expired trials and dispatches nurturing emails."""
    db_host = os.getenv("DB_HOST", "127.0.0.1")
    db_port = int(os.getenv("DB_PORT", "5432"))
    db_name = os.getenv("DB_NAME", "damdata")
    db_user = os.getenv("DB_USER", "postgres")
    db_pass = os.getenv("DB_PASS", "")
    conn_str = f"host={db_host} port={db_port} dbname={db_name} user={db_user} password={db_pass}"

    try:
        import asyncio

        import psycopg

        from clients.email_client import email_service, is_dummy_test_email

        with psycopg.connect(conn_str) as conn, conn.cursor() as cur:
            # 1. 48-hour Trial Warning
            cur.execute(
                """
                SELECT id, email, full_name, COALESCE(preferred_language, 'pl')
                FROM users
                WHERE tier = 'TRIAL'
                  AND marketing_opt_in = TRUE
                  AND trial_ends_at IS NOT NULL
                  AND trial_ends_at BETWEEN CURRENT_TIMESTAMP AND CURRENT_TIMESTAMP + INTERVAL '48 hours'
                  AND trial_warning_sent_at IS NULL;
                """
            )
            warning_users = cur.fetchall()
            for u in warning_users:
                user_id, email, full_name, pref_lang = u
                if email and not is_dummy_test_email(email):
                    print(f"📧 [Lifecycle] Sending 48h Trial Warning to {email} (lang: {pref_lang})...")
                    asyncio.run(email_service.send_trial_warning_email(email, full_name, days_left=2, lang=pref_lang))
                else:
                    print(f"ℹ️ [Lifecycle] Skipping dummy/test recipient {email} for 48h warning.")

                cur.execute(
                    "UPDATE users SET trial_warning_sent_at = CURRENT_TIMESTAMP WHERE id = %s;",
                    (user_id,),
                )
                conn.commit()

            # 2. Trial Expired Notification
            cur.execute(
                """
                SELECT id, email, full_name, COALESCE(preferred_language, 'pl')
                FROM users
                WHERE tier = 'TRIAL'
                  AND marketing_opt_in = TRUE
                  AND trial_ends_at IS NOT NULL
                  AND trial_ends_at <= CURRENT_TIMESTAMP
                  AND trial_expired_sent_at IS NULL;
                """
            )
            expired_users = cur.fetchall()
            for u in expired_users:
                user_id, email, full_name, pref_lang = u
                if email and not is_dummy_test_email(email):
                    print(f"📧 [Lifecycle] Sending Trial Expired Notice to {email} (lang: {pref_lang})...")
                    asyncio.run(email_service.send_trial_expired_email(email, full_name, lang=pref_lang))
                else:
                    print(f"ℹ️ [Lifecycle] Skipping dummy/test recipient {email} for expiration notice.")

                cur.execute(
                    "UPDATE users SET trial_expired_sent_at = CURRENT_TIMESTAMP WHERE id = %s;",
                    (user_id,),
                )
                conn.commit()
    except Exception as err:
        print(f"⚠️ [Lifecycle] Error processing trial lifecycle checks: {err}")


def run_full_sync_cycle(
    krs_pipeline: KrsPipeline,
    ceidg_pipeline: CeidgPipeline,
    vat_enricher: VatEnricher,
    integrity_mgr: DataIntegrityManager,
    is_initial: bool = False,
):
    """Executes a full synchronization cycle and reports a single heartbeat check-in to Sentry Crons."""
    print("\n🔄 [Scheduler] Starting pipeline synchronization cycle...")
    check_in_id = capture_cron_checkin(SENTRY_CRON_SLUG, status="in_progress")

    cycle_success = True
    try:
        if is_initial:
            safe_run(
                "KRS Incremental Sync",
                lambda: krs_pipeline.run_sync(limit=KRS_BATCH_LIMIT, filter_sp_z_oo=False),
            )
            safe_run(
                "CEIDG Incremental Sync",
                lambda: ceidg_pipeline.run_sync(page_size=CEIDG_PAGE_SIZE, max_pages=CEIDG_MAX_PAGES),
            )
            safe_run("VAT Whitelist Enrichment", lambda: vat_enricher.run_enrichment(limit=VAT_BATCH_LIMIT))
            safe_run("Deduplication Audit", lambda: integrity_mgr.scan_and_report())
            safe_run("Trial Lifecycle Checks", run_trial_lifecycle_checks)
        else:
            safe_run(
                "KRS Incremental Sync",
                lambda: krs_pipeline.run_sync(limit=KRS_BATCH_LIMIT, filter_sp_z_oo=False),
            )
            safe_run(
                "CEIDG Incremental Sync",
                lambda: ceidg_pipeline.run_sync(page_size=CEIDG_PAGE_SIZE, max_pages=CEIDG_MAX_PAGES),
            )
            safe_run(
                "VAT Whitelist Enrichment", lambda: vat_enricher.run_enrichment(limit=VAT_BATCH_LIMIT, batch_size=30)
            )
            safe_run("Trial Lifecycle Checks", run_trial_lifecycle_checks)
    except Exception:
        cycle_success = False

    if check_in_id:
        final_status = "ok" if cycle_success else "error"
        capture_cron_checkin(SENTRY_CRON_SLUG, status=final_status, check_in_id=check_in_id)

    print("🏁 [Scheduler] Pipeline synchronization cycle finished.")


def main():
    print("🚀 === DAMDATA AUTOMATED PIPELINE SCHEDULER STARTED ===")
    print(f"⚙️ Cadence: Primary Sync Every {SYNC_INTERVAL_MINUTES} minutes (CEIDG + KRS Biuletyn + VAT)")
    print(f"⚙️ Sentry Crons Monitor: {SENTRY_CRON_SLUG}")
    print(f"⚙️ Run on startup: {RUN_ON_STARTUP}")

    # Initialize Sentry error tracking if SENTRY_DSN is configured
    init_sentry()

    ceidg_pipeline = CeidgPipeline()
    krs_pipeline = KrsPipeline()
    vat_enricher = VatEnricher()
    integrity_mgr = DataIntegrityManager()

    last_cycle_run = datetime.min
    last_audit_run = datetime.min

    if RUN_ON_STARTUP:
        run_full_sync_cycle(krs_pipeline, ceidg_pipeline, vat_enricher, integrity_mgr, is_initial=True)
        now = datetime.now()
        last_cycle_run = now
        last_audit_run = now

    print(f"\n⏳ Entering scheduled polling loop (syncing every {SYNC_INTERVAL_MINUTES} minutes)...")

    while True:
        now = datetime.now()

        # 1. Main Sync Cycle Check (Every SYNC_INTERVAL_MINUTES)
        if now - last_cycle_run >= timedelta(minutes=SYNC_INTERVAL_MINUTES):
            run_full_sync_cycle(krs_pipeline, ceidg_pipeline, vat_enricher, integrity_mgr, is_initial=False)
            last_cycle_run = datetime.now()

        # 2. Weekly Audit Check
        if now - last_audit_run >= timedelta(days=7):
            safe_run("Weekly Deduplication Audit", lambda: integrity_mgr.scan_and_report())
            last_audit_run = datetime.now()

        time.sleep(60)


if __name__ == "__main__":
    main()
