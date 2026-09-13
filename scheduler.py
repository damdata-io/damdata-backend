"""
Automated background task scheduler for DamData pipelines:
- Runs CEIDG, KRS, and VAT Whitelist synchronizations periodically.
- Resilient loop with error handling, Sentry Crons heartbeat monitoring, and structured logging.
"""

import asyncio
import os
import threading
import time
from datetime import UTC, datetime, timedelta

from dotenv import load_dotenv
from psycopg_pool import AsyncConnectionPool

from clients.monitoring import init_sentry
from db.deduplicate import DataIntegrityManager
from pipelines.ceidg_pipeline import CeidgPipeline
from pipelines.enrichment_pipeline import EnrichmentPipeline
from pipelines.krs_pipeline import KrsPipeline
from pipelines.vat_enricher import VatEnricher

load_dotenv()

# Configuration from environment variables
SYNC_INTERVAL_MINUTES = int(os.getenv("SYNC_INTERVAL_MINUTES", "15"))
CEIDG_PAGE_SIZE = int(os.getenv("CEIDG_PAGE_SIZE", "25"))
CEIDG_MAX_PAGES = int(os.getenv("CEIDG_MAX_PAGES", "4"))
KRS_BATCH_LIMIT = int(os.getenv("KRS_BATCH_LIMIT", "100"))
VAT_BATCH_LIMIT = int(os.getenv("VAT_BATCH_LIMIT", "60"))
ENRICHMENT_BATCH_LIMIT = int(os.getenv("ENRICHMENT_BATCH_LIMIT", "25"))
ENRICHMENT_CONCURRENCY = int(os.getenv("ENRICHMENT_CONCURRENCY", "3"))
RUN_ON_STARTUP = os.getenv("RUN_ON_STARTUP", "true").lower() in ("true", "1", "yes")
SENTRY_CRON_SLUG = os.getenv("SENTRY_CRON_SLUG", "damdata-scheduler")
SENTRY_CRON_ENABLED = os.getenv("SENTRY_CRON_ENABLED", "true").lower() in ("true", "1", "yes")


def get_db_conn_str() -> str:
    """Builds standard PostgreSQL connection string from environment variables."""
    db_host = os.getenv("DB_HOST", "127.0.0.1")
    db_port = int(os.getenv("DB_PORT", "5432"))
    db_name = os.getenv("DB_NAME", "damdata")
    db_user = os.getenv("DB_USER", "postgres")
    db_pass = os.getenv("DB_PASS", "")
    return f"host={db_host} port={db_port} dbname={db_name} user={db_user} password={db_pass}"


class SchedulerAsyncRunner:
    """
    Dedicated background runner managing an asyncio event loop and a shared AsyncConnectionPool
    for the entire lifespan of the scheduler process.
    Prevents connection spikes, repeated TLS handshakes, and max_connections exhaustion.
    """

    def __init__(self, conn_str: str, min_size: int = 1, max_size: int = 5, timeout: float = 30.0):
        self.conn_str = conn_str
        self.min_size = min_size
        self.max_size = max_size
        self.timeout = timeout
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="SchedulerAsyncLoop", daemon=True)
        self._thread.start()
        self.pool: AsyncConnectionPool | None = None

        async def _open():
            self.pool = AsyncConnectionPool(
                conninfo=self.conn_str,
                min_size=self.min_size,
                max_size=self.max_size,
                timeout=self.timeout,
                open=False,
            )
            await self.pool.open(wait=False)
            return self.pool

        future = asyncio.run_coroutine_threadsafe(_open(), self._loop)
        future.result(timeout=15.0)

    def _run_loop(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def run(self, coro, timeout: float | None = 60.0):
        """Executes a coroutine thread-safely on the dedicated event loop."""
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout=timeout)

    def close(self):
        """Closes the connection pool and stops the event loop gracefully."""
        if self.pool and not getattr(self.pool, "closed", False):
            try:
                future = asyncio.run_coroutine_threadsafe(self.pool.close(), self._loop)
                future.result(timeout=5.0)
            except Exception as e:
                print(f"⚠️ [Scheduler Pool] Error closing pool: {e}")
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=3.0)
        print("🔌 [Scheduler Pool] Shared connection pool closed gracefully.")


_scheduler_runner: SchedulerAsyncRunner | None = None


def init_scheduler_pool(conn_str: str | None = None) -> AsyncConnectionPool:
    """Initializes the process-wide shared AsyncConnectionPool for the scheduler."""
    global _scheduler_runner
    if _scheduler_runner is None or _scheduler_runner.pool is None or getattr(_scheduler_runner.pool, "closed", False):
        conn = conn_str or get_db_conn_str()
        _scheduler_runner = SchedulerAsyncRunner(conn)
    return _scheduler_runner.pool


def close_scheduler_pool(pool: AsyncConnectionPool | None = None) -> None:
    """Closes the process-wide shared AsyncConnectionPool gracefully."""
    global _scheduler_runner
    if _scheduler_runner is not None:
        _scheduler_runner.close()
        _scheduler_runner = None


def get_scheduler_pool() -> AsyncConnectionPool | None:
    """Returns active shared pool or None if not initialized."""
    if _scheduler_runner is not None and not getattr(_scheduler_runner.pool, "closed", False):
        return _scheduler_runner.pool
    return None


def run_scheduler_coro(coro, pool: AsyncConnectionPool | None = None):
    """Executes a coroutine on the dedicated scheduler runner loop or via asyncio.run."""
    global _scheduler_runner
    if _scheduler_runner is not None and (pool is None or pool is _scheduler_runner.pool):
        return _scheduler_runner.run(coro)
    return asyncio.run(coro)


def capture_cron_checkin(
    monitor_slug: str,
    status: str,
    check_in_id: str | None = None,
    duration: float | None = None,
) -> str | None:
    """Safely records Sentry Crons heartbeat check-in with auto-provisioning config."""
    if not SENTRY_CRON_ENABLED or not monitor_slug:
        return None

    try:
        import sentry_sdk
        from sentry_sdk.crons import capture_checkin

        if 60 % SYNC_INTERVAL_MINUTES == 0:
            schedule = {"type": "crontab", "value": f"*/{SYNC_INTERVAL_MINUTES} * * * *"}
        else:
            schedule = {"type": "interval", "value": SYNC_INTERVAL_MINUTES, "unit": "minute"}

        monitor_config = {
            "schedule": schedule,
            "checkin_margin": 10,
            "max_runtime": 15,
            "failure_issue_threshold": 2,
            "recovery_threshold": 1,
        }
        cid = capture_checkin(
            monitor_slug=monitor_slug,
            status=status,
            check_in_id=check_in_id,
            duration=duration,
            monitor_config=monitor_config if not check_in_id else None,
        )
        sentry_sdk.flush(timeout=3.0)
        return cid
    except Exception as e:
        print(f"⚠️ [Sentry Crons] Error recording check-in ({status}): {e}")
        return None


def calculate_next_run(interval_minutes: int, from_time: datetime | None = None) -> datetime:
    """
    Calculates the next scheduled execution time with zero drift:
    - If interval divides 60 evenly (e.g. 5, 10, 15, 20, 30), aligns to wall-clock minute boundaries (:00, :15, :30, :45).
    - Otherwise, schedules relative to from_time + interval.
    """
    now = from_time or datetime.now()

    if 60 % interval_minutes == 0:
        minute_delta = interval_minutes - (now.minute % interval_minutes)
        candidate = (now + timedelta(minutes=minute_delta)).replace(second=0, microsecond=0)
        if (candidate - now).total_seconds() < 15:
            candidate += timedelta(minutes=interval_minutes)
        return candidate
    return now + timedelta(minutes=interval_minutes)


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


async def _process_trial_lifecycle_checks_async(pool: AsyncConnectionPool) -> None:
    """Asynchronously checks for expiring and expired trials and dispatches nurturing emails."""
    from clients.email_client import email_service, is_dummy_test_email

    async with pool.connection() as async_conn, async_conn.cursor() as cur:
        # 1. 48-hour Trial Warning
        await cur.execute(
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
        warning_users = await cur.fetchall()
        for u in warning_users:
            user_id, email, full_name, pref_lang = u
            if email and not is_dummy_test_email(email):
                print(f"📧 [Lifecycle] Sending 48h Trial Warning to {email} (lang: {pref_lang})...")
                await email_service.send_trial_warning_email(email, full_name, days_left=2, lang=pref_lang)
            else:
                print(f"ℹ️ [Lifecycle] Skipping dummy/test recipient {email} for 48h warning.")

            await cur.execute(
                "UPDATE users SET trial_warning_sent_at = CURRENT_TIMESTAMP WHERE id = %s;",
                (user_id,),
            )
            await async_conn.commit()

        # 2. Trial Expired Notification
        await cur.execute(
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
        expired_users = await cur.fetchall()
        for u in expired_users:
            user_id, email, full_name, pref_lang = u
            if email and not is_dummy_test_email(email):
                print(f"📧 [Lifecycle] Sending Trial Expired Notice to {email} (lang: {pref_lang})...")
                await email_service.send_trial_expired_email(email, full_name, lang=pref_lang)
            else:
                print(f"ℹ️ [Lifecycle] Skipping dummy/test recipient {email} for expiration notice.")

            await cur.execute(
                "UPDATE users SET trial_expired_sent_at = CURRENT_TIMESTAMP WHERE id = %s;",
                (user_id,),
            )
            await async_conn.commit()


def run_trial_lifecycle_checks(pool: AsyncConnectionPool | None = None):
    """Checks for expiring and expired trials and dispatches nurturing emails."""
    effective_pool = pool or get_scheduler_pool()

    if effective_pool is not None:
        try:
            run_scheduler_coro(_process_trial_lifecycle_checks_async(effective_pool), pool=effective_pool)
            return
        except Exception as err:
            print(f"⚠️ [Lifecycle] Error in async trial lifecycle checks: {err}")
            return

    conn_str = get_db_conn_str()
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


async def _process_daily_lead_alerts_async(pool: AsyncConnectionPool, now_utc: datetime, is_monday: bool) -> None:
    """Asynchronously processes active lead alerts using a single shared database connection from the pool."""
    import json

    from api.services.company_service import CompanyFilterParams, search_companies
    from clients.email_client import email_service, is_dummy_test_email

    async with pool.connection() as async_db:
        async with async_db.cursor() as cur:
            await cur.execute(
                """
                SELECT a.id, a.user_id, a.name, a.filters, u.email, u.full_name, COALESCE(u.preferred_language, 'pl'), COALESCE(a.frequency, 'DAILY')
                FROM user_lead_alerts a
                JOIN users u ON u.id = a.user_id
                WHERE a.is_active = TRUE
                  AND u.is_active = TRUE
                  AND u.marketing_opt_in = TRUE
                  AND (
                      (COALESCE(a.frequency, 'DAILY') = 'DAILY' AND (a.last_sent_at IS NULL OR a.last_sent_at <= CURRENT_TIMESTAMP - INTERVAL '20 hours'))
                      OR
                      (%(is_monday)s = TRUE AND COALESCE(a.frequency, 'DAILY') = 'WEEKLY' AND (a.last_sent_at IS NULL OR a.last_sent_at <= CURRENT_TIMESTAMP - INTERVAL '6 days'))
                  );
                """,
                {"is_monday": is_monday},
            )
            alerts = await cur.fetchall()

        if not alerts:
            return

        print(f"🔔 [Lead Alerts] Found {len(alerts)} active lead alerts to process (is_monday={is_monday})...")

        for a_row in alerts:
            alert_id, user_id, alert_name, filters_json, email, full_name, pref_lang, frequency = a_row
            if not email or is_dummy_test_email(email):
                continue

            freq = (frequency or "DAILY").strip().upper()
            if freq == "WEEKLY" and not is_monday:
                continue

            filters_dict = filters_json if isinstance(filters_json, dict) else json.loads(filters_json or "{}")
            days_back = 7 if freq == "WEEKLY" else 1
            date_from = (now_utc - timedelta(days=days_back)).date()

            filter_params = CompanyFilterParams(
                date_from=date_from,
                voivodeship=filters_dict.get("voivodeship"),
                city=filters_dict.get("city"),
                pkd=filters_dict.get("pkd"),
                legal_form=filters_dict.get("legal_form"),
                is_vat_active=filters_dict.get("is_vat_active"),
                has_email=filters_dict.get("has_email"),
                has_phone=filters_dict.get("has_phone"),
                has_website=filters_dict.get("has_website"),
                custom_domain_only=filters_dict.get("custom_domain_only"),
                limit=10 if freq == "WEEKLY" else 5,
            )

            items, pagination = await search_companies(async_db, filter_params, is_guest=False)
            matching_count = pagination.total_items if pagination else len(items)

            if matching_count > 0:
                print(
                    f"📧 [Lead Alerts] Sending {freq} digest for '{alert_name}' (+{matching_count} leads) to {email}..."
                )
                leads_sample = []
                for item in items[: (10 if freq == "WEEKLY" else 5)]:
                    leads_sample.append(
                        {
                            "name": item.name,
                            "tax_id": item.tax_id,
                            "city": item.main_address.city if item.main_address else "Polska",
                            "pkd_code": item.main_pkd.code
                            if item.main_pkd
                            else (item.pkd_codes[0] if item.pkd_codes else "N/A"),
                            "pkd_desc": item.main_pkd.description if item.main_pkd else "",
                            "has_email": bool(
                                item.email or (item.contacts and any(c.type == "EMAIL" for c in item.contacts))
                            ),
                            "has_phone": bool(
                                item.phone
                                or (item.contacts and any(c.type in ("PHONE", "MOBILE") for c in item.contacts))
                            ),
                            "has_website": bool(
                                item.website or (item.contacts and any(c.type == "WEBSITE" for c in item.contacts))
                            ),
                            "has_custom_domain": bool(
                                item.contacts and any(c.type == "EMAIL" and c.is_custom_domain for c in item.contacts)
                            ),
                        }
                    )

                await email_service.send_daily_lead_alert_email(
                    email=email,
                    user_name=full_name or "Użytkowniku",
                    alert_name=alert_name,
                    matching_count=matching_count,
                    leads=leads_sample,
                    alert_id=str(alert_id),
                    lang=pref_lang,
                    frequency=freq,
                )

                async with async_db.cursor() as cur:
                    await cur.execute(
                        "UPDATE user_lead_alerts SET last_sent_at = CURRENT_TIMESTAMP, last_lead_count = %(count)s WHERE id = %(id)s;",
                        {"id": alert_id, "count": matching_count},
                    )
                    await async_db.commit()


def run_daily_lead_alerts(pool: AsyncConnectionPool | None = None):
    """Checks for active saved search alerts and sends daily or weekly lead digests for fresh registrations.

    - DAILY alerts: dispatched once every 24h (min 20h since last send) with leads from the last 24h.
    - WEEKLY alerts: dispatched on Mondays (min 6 days since last send) with leads from the last 7 days.
    """
    effective_pool = pool or get_scheduler_pool()

    if effective_pool is not None:
        try:
            now_utc = datetime.now(UTC)
            is_monday = now_utc.weekday() == 0
            run_scheduler_coro(
                _process_daily_lead_alerts_async(effective_pool, now_utc, is_monday), pool=effective_pool
            )
            return
        except Exception as err:
            print(f"⚠️ [Lead Alerts] Error in async lead alerts: {err}")
            return

    # Fallback when no pool is pre-initialized (e.g. legacy/mocked tests)
    conn_str = get_db_conn_str()
    try:
        import asyncio
        import json

        import psycopg
        from psycopg_pool import AsyncConnectionPool

        from api.services.company_service import CompanyFilterParams, search_companies
        from clients.email_client import email_service, is_dummy_test_email

        now_utc = datetime.now(UTC)
        is_monday = now_utc.weekday() == 0

        with psycopg.connect(conn_str) as conn, conn.cursor() as cur:
            # Query active alerts for active users:
            cur.execute(
                """
                SELECT a.id, a.user_id, a.name, a.filters, u.email, u.full_name, COALESCE(u.preferred_language, 'pl'), COALESCE(a.frequency, 'DAILY')
                FROM user_lead_alerts a
                JOIN users u ON u.id = a.user_id
                WHERE a.is_active = TRUE
                  AND u.is_active = TRUE
                  AND u.marketing_opt_in = TRUE
                  AND (
                      (COALESCE(a.frequency, 'DAILY') = 'DAILY' AND (a.last_sent_at IS NULL OR a.last_sent_at <= CURRENT_TIMESTAMP - INTERVAL '20 hours'))
                      OR
                      (%(is_monday)s = TRUE AND COALESCE(a.frequency, 'DAILY') = 'WEEKLY' AND (a.last_sent_at IS NULL OR a.last_sent_at <= CURRENT_TIMESTAMP - INTERVAL '6 days'))
                  );
                """,
                {"is_monday": is_monday},
            )
            alerts = cur.fetchall()

        if not alerts:
            return

        print(f"🔔 [Lead Alerts] Found {len(alerts)} active lead alerts to process (is_monday={is_monday})...")

        async def process_alerts():
            async with (
                AsyncConnectionPool(conninfo=conn_str, min_size=1, max_size=3) as fallback_pool,
                fallback_pool.connection() as async_db,
            ):
                for a_row in alerts:
                    alert_id, user_id, alert_name, filters_json, email, full_name, pref_lang, frequency = a_row
                    if not email or is_dummy_test_email(email):
                        continue

                    freq = (frequency or "DAILY").strip().upper()
                    if freq == "WEEKLY" and not is_monday:
                        continue

                    filters_dict = filters_json if isinstance(filters_json, dict) else json.loads(filters_json or "{}")
                    days_back = 7 if freq == "WEEKLY" else 1
                    date_from = (now_utc - timedelta(days=days_back)).date()

                    filter_params = CompanyFilterParams(
                        date_from=date_from,
                        voivodeship=filters_dict.get("voivodeship"),
                        city=filters_dict.get("city"),
                        pkd=filters_dict.get("pkd"),
                        legal_form=filters_dict.get("legal_form"),
                        is_vat_active=filters_dict.get("is_vat_active"),
                        has_email=filters_dict.get("has_email"),
                        has_phone=filters_dict.get("has_phone"),
                        has_website=filters_dict.get("has_website"),
                        custom_domain_only=filters_dict.get("custom_domain_only"),
                        limit=10 if freq == "WEEKLY" else 5,
                    )

                    items, pagination = await search_companies(async_db, filter_params, is_guest=False)
                    matching_count = pagination.total_items if pagination else len(items)

                    if matching_count > 0:
                        print(
                            f"📧 [Lead Alerts] Sending {freq} digest for '{alert_name}' (+{matching_count} leads) to {email}..."
                        )
                        leads_sample = []
                        for item in items[: (10 if freq == "WEEKLY" else 5)]:
                            leads_sample.append(
                                {
                                    "name": item.name,
                                    "tax_id": item.tax_id,
                                    "city": item.main_address.city if item.main_address else "Polska",
                                    "pkd_code": item.main_pkd.code
                                    if item.main_pkd
                                    else (item.pkd_codes[0] if item.pkd_codes else "N/A"),
                                    "pkd_desc": item.main_pkd.description if item.main_pkd else "",
                                    "has_email": bool(
                                        item.email or (item.contacts and any(c.type == "EMAIL" for c in item.contacts))
                                    ),
                                    "has_phone": bool(
                                        item.phone
                                        or (item.contacts and any(c.type in ("PHONE", "MOBILE") for c in item.contacts))
                                    ),
                                    "has_website": bool(
                                        item.website
                                        or (item.contacts and any(c.type == "WEBSITE" for c in item.contacts))
                                    ),
                                    "has_custom_domain": bool(
                                        item.contacts
                                        and any(c.type == "EMAIL" and c.is_custom_domain for c in item.contacts)
                                    ),
                                }
                            )

                        await email_service.send_daily_lead_alert_email(
                            email=email,
                            user_name=full_name or "Użytkowniku",
                            alert_name=alert_name,
                            matching_count=matching_count,
                            leads=leads_sample,
                            alert_id=str(alert_id),
                            lang=pref_lang,
                            frequency=freq,
                        )

                        async with async_db.cursor() as cur:
                            await cur.execute(
                                "UPDATE user_lead_alerts SET last_sent_at = CURRENT_TIMESTAMP, last_lead_count = %(count)s WHERE id = %(id)s;",
                                {"id": alert_id, "count": matching_count},
                            )
                            await async_db.commit()

        asyncio.run(process_alerts())

    except Exception as err:
        print(f"⚠️ [Lead Alerts] Error processing lead alerts: {err}")


async def _process_webhook_retries_async(pool: AsyncConnectionPool, batch_size: int = 50) -> tuple[int, int]:
    """Asynchronously retries failed webhooks using a pooled connection."""
    from api.services.webhook_service import retry_failed_webhooks

    async with pool.connection() as async_conn:
        return await retry_failed_webhooks(async_conn, batch_size=batch_size)


def run_webhook_retries(pool: AsyncConnectionPool | None = None):
    """Polls for pending or failed webhook deliveries and re-attempts delivery with exponential backoff."""
    effective_pool = pool or get_scheduler_pool()

    if effective_pool is not None:
        try:
            succeeded, failed = run_scheduler_coro(
                _process_webhook_retries_async(effective_pool, batch_size=50), pool=effective_pool
            )
            if succeeded > 0 or failed > 0:
                print(f"🔄 [Webhook Retries] Processed retries: {succeeded} succeeded, {failed} failed/re-queued.")
            return
        except Exception as err:
            print(f"⚠️ [Webhook Retries] Error in async webhook retries: {err}")
            return

    conn_str = get_db_conn_str()
    from api.services.webhook_service import retry_failed_webhooks_sync

    succeeded, failed = retry_failed_webhooks_sync(conn_str, batch_size=50)
    if succeeded > 0 or failed > 0:
        print(f"🔄 [Webhook Retries] Processed retries: {succeeded} succeeded, {failed} failed/re-queued.")


def run_full_sync_cycle(
    krs_pipeline: KrsPipeline,
    ceidg_pipeline: CeidgPipeline,
    vat_enricher: VatEnricher,
    integrity_mgr: DataIntegrityManager,
    enrichment_pipeline: EnrichmentPipeline | None = None,
    pool: AsyncConnectionPool | None = None,
    is_initial: bool = False,
):
    """Executes a full synchronization cycle and reports a single heartbeat check-in to Sentry Crons."""
    print("\n🔄 [Scheduler] Starting pipeline synchronization cycle...")
    start_time = time.time()
    check_in_id = capture_cron_checkin(SENTRY_CRON_SLUG, status="in_progress")

    effective_pool = pool or get_scheduler_pool()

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
            safe_run("Deduplication Auto-Fix", lambda: integrity_mgr.auto_fix())
            safe_run("VAT Whitelist Enrichment", lambda: vat_enricher.run_enrichment(limit=VAT_BATCH_LIMIT))
            if enrichment_pipeline:
                safe_run(
                    "Digital Footprint & Web Enrichment",
                    lambda: enrichment_pipeline.run_sync_batch(
                        limit=ENRICHMENT_BATCH_LIMIT,
                        concurrency=ENRICHMENT_CONCURRENCY,
                    ),
                )
            safe_run("Deduplication Audit", lambda: integrity_mgr.scan_and_report())
            safe_run("Trial Lifecycle Checks", lambda: run_trial_lifecycle_checks(pool=effective_pool))
            safe_run("Daily Lead Alerts", lambda: run_daily_lead_alerts(pool=effective_pool))
            safe_run("Webhook Retries", lambda: run_webhook_retries(pool=effective_pool))
        else:
            safe_run(
                "KRS Incremental Sync",
                lambda: krs_pipeline.run_sync(limit=KRS_BATCH_LIMIT, filter_sp_z_oo=False),
            )
            safe_run(
                "CEIDG Incremental Sync",
                lambda: ceidg_pipeline.run_sync(page_size=CEIDG_PAGE_SIZE, max_pages=CEIDG_MAX_PAGES),
            )
            safe_run("Deduplication Auto-Fix", lambda: integrity_mgr.auto_fix())
            safe_run(
                "VAT Whitelist Enrichment", lambda: vat_enricher.run_enrichment(limit=VAT_BATCH_LIMIT, batch_size=30)
            )
            if enrichment_pipeline:
                safe_run(
                    "Digital Footprint & Web Enrichment",
                    lambda: enrichment_pipeline.run_sync_batch(
                        limit=ENRICHMENT_BATCH_LIMIT,
                        concurrency=ENRICHMENT_CONCURRENCY,
                    ),
                )
            safe_run("Trial Lifecycle Checks", lambda: run_trial_lifecycle_checks(pool=effective_pool))
            safe_run("Daily Lead Alerts", lambda: run_daily_lead_alerts(pool=effective_pool))
            safe_run("Webhook Retries", lambda: run_webhook_retries(pool=effective_pool))
    except Exception as exc:
        print(f"❌ [Scheduler] Unexpected error during sync cycle: {exc}")
        cycle_success = False
    finally:
        duration_s = round(time.time() - start_time, 2)
        if check_in_id:
            final_status = "ok" if cycle_success else "error"
            capture_cron_checkin(
                SENTRY_CRON_SLUG,
                status=final_status,
                check_in_id=check_in_id,
                duration=duration_s,
            )
        print(f"🏁 [Scheduler] Pipeline synchronization cycle finished in {duration_s}s (success={cycle_success}).")


def main():
    print("🚀 === DAMDATA AUTOMATED PIPELINE SCHEDULER STARTED ===")
    print(f"⚙️ Cadence: Primary Sync Every {SYNC_INTERVAL_MINUTES} minutes (CEIDG + KRS Biuletyn + VAT + Web)")
    print(f"⚙️ Sentry Crons Monitor: {SENTRY_CRON_SLUG if SENTRY_CRON_ENABLED else 'Disabled'}")
    print(f"⚙️ Run on startup: {RUN_ON_STARTUP}")

    # Initialize Sentry error tracking if SENTRY_DSN is configured
    init_sentry()

    ceidg_pipeline = CeidgPipeline()
    krs_pipeline = KrsPipeline()
    vat_enricher = VatEnricher()
    integrity_mgr = DataIntegrityManager()
    enrichment_pipeline = EnrichmentPipeline()

    last_audit_run = datetime.now()
    last_webhook_retry_run = datetime.now()

    # Initialize process-wide shared AsyncConnectionPool
    shared_pool = None
    try:
        shared_pool = init_scheduler_pool()
        print("🔌 [Scheduler] Initialized shared AsyncConnectionPool for scheduler tasks.")
    except Exception as pool_err:
        print(f"⚠️ [Scheduler] Could not pre-warm shared pool: {pool_err}. Falling back to on-demand.")

    try:
        if RUN_ON_STARTUP:
            run_full_sync_cycle(
                krs_pipeline,
                ceidg_pipeline,
                vat_enricher,
                integrity_mgr,
                enrichment_pipeline=enrichment_pipeline,
                pool=shared_pool,
                is_initial=True,
            )

        next_cycle_run = calculate_next_run(SYNC_INTERVAL_MINUTES)
        print(f"\n⏳ Entering zero-drift scheduled loop. Next cycle at: {next_cycle_run.strftime('%Y-%m-%d %H:%M:%S')}")

        while True:
            now = datetime.now()

            # 1. Main Sync Cycle Check
            if now >= next_cycle_run:
                run_full_sync_cycle(
                    krs_pipeline,
                    ceidg_pipeline,
                    vat_enricher,
                    integrity_mgr,
                    enrichment_pipeline=enrichment_pipeline,
                    pool=shared_pool,
                    is_initial=False,
                )
                next_cycle_run = calculate_next_run(SYNC_INTERVAL_MINUTES)
                print(f"⏳ Next scheduled cycle at: {next_cycle_run.strftime('%Y-%m-%d %H:%M:%S')}")

            # 2. Frequent Webhook Retry Check (Every 1 minute)
            if now - last_webhook_retry_run >= timedelta(minutes=1):
                safe_run("Webhook Retries", lambda: run_webhook_retries(pool=shared_pool))
                last_webhook_retry_run = datetime.now()

            # 3. Weekly Audit Check
            if now - last_audit_run >= timedelta(days=7):
                safe_run("Weekly Deduplication Audit", lambda: integrity_mgr.scan_and_report())
                last_audit_run = datetime.now()

            remaining_seconds = (next_cycle_run - datetime.now()).total_seconds()
            sleep_duration = max(1.0, min(5.0, remaining_seconds))
            time.sleep(sleep_duration)
    finally:
        if shared_pool is not None:
            close_scheduler_pool(shared_pool)


if __name__ == "__main__":
    main()
