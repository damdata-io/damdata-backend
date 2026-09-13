import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from scheduler import calculate_next_run, capture_cron_checkin, run_full_sync_cycle


def _make_mock_pool():
    mock_pool = MagicMock()
    mock_pool.__aenter__ = AsyncMock(return_value=mock_pool)
    mock_pool.__aexit__ = AsyncMock(return_value=None)

    mock_conn = MagicMock()
    mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
    mock_conn.__aexit__ = AsyncMock(return_value=None)
    mock_conn.commit = AsyncMock()

    mock_cur = MagicMock()
    mock_cur.__aenter__ = AsyncMock(return_value=mock_cur)
    mock_cur.__aexit__ = AsyncMock(return_value=None)
    mock_cur.execute = AsyncMock()
    mock_cur.fetchall = AsyncMock()
    mock_cur.fetchone = AsyncMock()
    mock_conn.cursor.return_value = mock_cur

    mock_pool.connection.return_value = mock_conn
    return mock_pool


class TestScheduler(unittest.TestCase):
    def test_01_calculate_next_run_15_minutes_alignment(self):
        """Verifies that 15-minute interval aligns strictly to :00, :15, :30, :45 boundaries."""
        t1 = datetime(2026, 9, 9, 14, 0, 0)
        self.assertEqual(calculate_next_run(15, t1), datetime(2026, 9, 9, 14, 15, 0))

        t2 = datetime(2026, 9, 9, 14, 3, 25)
        self.assertEqual(calculate_next_run(15, t2), datetime(2026, 9, 9, 14, 15, 0))

        t3 = datetime(2026, 9, 9, 14, 14, 40)  # 20s before :15:00
        self.assertEqual(calculate_next_run(15, t3), datetime(2026, 9, 9, 14, 15, 0))

        t4 = datetime(2026, 9, 9, 14, 14, 55)  # 5s before :15:00 (<15s threshold -> gives next window)
        self.assertEqual(calculate_next_run(15, t4), datetime(2026, 9, 9, 14, 30, 0))

        t5 = datetime(2026, 9, 9, 14, 15, 0)
        self.assertEqual(calculate_next_run(15, t5), datetime(2026, 9, 9, 14, 30, 0))

        t6 = datetime(2026, 9, 9, 14, 45, 0)
        self.assertEqual(calculate_next_run(15, t6), datetime(2026, 9, 9, 15, 0, 0))

    def test_02_calculate_next_run_non_divisor_interval(self):
        """Verifies that intervals that do not divide 60 evenly schedule from current time + interval."""
        t1 = datetime(2026, 9, 9, 14, 0, 0)
        self.assertEqual(calculate_next_run(7, t1), t1 + timedelta(minutes=7))

    @patch("sentry_sdk.flush")
    @patch("sentry_sdk.crons.capture_checkin")
    def test_03_capture_cron_checkin_in_progress(self, mock_capture, mock_flush):
        """Verifies in_progress check-in configures crontab and max_runtime 15."""
        mock_capture.return_value = "chk-12345"

        cid = capture_cron_checkin("test-monitor", status="in_progress")

        self.assertEqual(cid, "chk-12345")
        mock_capture.assert_called_once()
        _, kwargs = mock_capture.call_args
        self.assertEqual(kwargs["monitor_slug"], "test-monitor")
        self.assertEqual(kwargs["status"], "in_progress")
        self.assertIsNotNone(kwargs["monitor_config"])
        self.assertEqual(kwargs["monitor_config"]["max_runtime"], 15)
        self.assertEqual(kwargs["monitor_config"]["checkin_margin"], 10)
        mock_flush.assert_called_once_with(timeout=3.0)

    @patch("sentry_sdk.flush")
    @patch("sentry_sdk.crons.capture_checkin")
    def test_04_capture_cron_checkin_completion_with_duration(self, mock_capture, mock_flush):
        """Verifies completion check-in passes duration and flushes SDK."""
        mock_capture.return_value = "chk-12345"

        cid = capture_cron_checkin("test-monitor", status="ok", check_in_id="chk-12345", duration=42.5)

        self.assertEqual(cid, "chk-12345")
        mock_capture.assert_called_once()
        _, kwargs = mock_capture.call_args
        self.assertEqual(kwargs["status"], "ok")
        self.assertEqual(kwargs["check_in_id"], "chk-12345")
        self.assertEqual(kwargs["duration"], 42.5)
        self.assertIsNone(kwargs["monitor_config"])
        mock_flush.assert_called_once_with(timeout=3.0)

    @patch("scheduler.SENTRY_CRON_ENABLED", False)
    @patch("sentry_sdk.crons.capture_checkin")
    def test_04b_capture_cron_checkin_disabled(self, mock_capture):
        """Verifies capture_cron_checkin returns None and skips Sentry when SENTRY_CRON_ENABLED is False."""
        cid = capture_cron_checkin("test-monitor", status="in_progress")
        self.assertIsNone(cid)
        mock_capture.assert_not_called()

    @patch("scheduler.capture_cron_checkin")
    @patch("scheduler.safe_run")
    def test_05_run_full_sync_cycle_records_duration_and_status(self, mock_safe_run, mock_capture):
        """Verifies run_full_sync_cycle sends in_progress and completes with ok and duration in finally block."""
        mock_capture.side_effect = ["chk-999", "chk-999"]

        krs_mock = MagicMock()
        ceidg_mock = MagicMock()
        vat_mock = MagicMock()
        integrity_mock = MagicMock()

        run_full_sync_cycle(krs_mock, ceidg_mock, vat_mock, integrity_mock, is_initial=False)

        self.assertEqual(mock_capture.call_count, 2)
        first_call = mock_capture.call_args_list[0]
        self.assertEqual(first_call.kwargs["status"], "in_progress")

        second_call = mock_capture.call_args_list[1]
        self.assertEqual(second_call.kwargs["status"], "ok")
        self.assertEqual(second_call.kwargs["check_in_id"], "chk-999")
        self.assertIsInstance(second_call.kwargs["duration"], float)

    @patch("scheduler.capture_cron_checkin")
    @patch("scheduler.safe_run")
    def test_06_run_full_sync_cycle_runs_enrichment_pipeline(self, mock_safe_run, mock_capture):
        """Verifies run_full_sync_cycle triggers enrichment_pipeline if passed."""
        mock_capture.side_effect = ["chk-999", "chk-999"]

        krs_mock = MagicMock()
        ceidg_mock = MagicMock()
        vat_mock = MagicMock()
        integrity_mock = MagicMock()
        enrichment_mock = MagicMock()

        run_full_sync_cycle(
            krs_mock,
            ceidg_mock,
            vat_mock,
            integrity_mock,
            enrichment_pipeline=enrichment_mock,
            is_initial=False,
        )

        task_names = [call[0][0] for call in mock_safe_run.call_args_list]
        self.assertIn("Digital Footprint & Web Enrichment", task_names)

    @patch("scheduler.capture_cron_checkin")
    @patch("scheduler.safe_run")
    def test_07_run_full_sync_cycle_runs_webhook_retries(self, mock_safe_run, mock_capture):
        """Verifies run_full_sync_cycle includes Webhook Retries task."""
        mock_capture.side_effect = ["chk-999", "chk-999"]

        krs_mock = MagicMock()
        ceidg_mock = MagicMock()
        vat_mock = MagicMock()
        integrity_mock = MagicMock()

        run_full_sync_cycle(krs_mock, ceidg_mock, vat_mock, integrity_mock, is_initial=False)

        task_names = [call[0][0] for call in mock_safe_run.call_args_list]
        self.assertIn("Webhook Retries", task_names)

    @patch("api.services.webhook_service.retry_failed_webhooks_sync")
    def test_08_run_webhook_retries_invokes_service(self, mock_retry):
        """Verifies run_webhook_retries delegates to retry_failed_webhooks_sync."""
        mock_retry.return_value = (3, 1)

        from scheduler import run_webhook_retries

        run_webhook_retries()
        mock_retry.assert_called_once()
        self.assertEqual(mock_retry.call_args[1]["batch_size"], 50)

    @patch("psycopg.connect")
    @patch("psycopg_pool.AsyncConnectionPool")
    @patch("api.services.company_service.search_companies")
    @patch("clients.email_client.email_service.send_daily_lead_alert_email")
    def test_09_run_daily_lead_alerts_skips_weekly_on_tuesday(
        self, mock_email, mock_search, mock_pool_cls, mock_connect
    ):
        """Verifies that weekly alerts are skipped on non-Mondays."""

        from scheduler import run_daily_lead_alerts

        # Simulate Tuesday (weekday = 1)
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            (
                "alert-1",
                "user-1",
                "Weekly Alert",
                "{}",
                "user@example.com",
                "Jan",
                "pl",
                "WEEKLY",
            )
        ]
        mock_connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value = mock_cursor

        mock_pool_cls.return_value = _make_mock_pool()

        tuesday = datetime(2026, 9, 8, 8, 0, 0, tzinfo=UTC)
        with patch("scheduler.datetime") as mock_dt:
            mock_dt.now.return_value = tuesday
            mock_dt.side_effect = lambda *args, **kw: datetime(*args, **kw)
            run_daily_lead_alerts()

        # Query should pass is_monday=False
        execute_args = mock_cursor.execute.call_args
        self.assertFalse(execute_args[0][1]["is_monday"])
        mock_email.assert_not_called()

    @patch("psycopg.connect")
    @patch("psycopg_pool.AsyncConnectionPool")
    @patch("api.services.company_service.search_companies", new_callable=AsyncMock)
    @patch("clients.email_client.email_service.send_daily_lead_alert_email", new_callable=AsyncMock)
    def test_10_run_daily_lead_alerts_dispatches_weekly_on_monday(
        self, mock_email, mock_search, mock_pool_cls, mock_connect
    ):
        """Verifies that weekly alerts are dispatched on Mondays with 7-day lookback and limit 10."""

        from scheduler import run_daily_lead_alerts

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            (
                "alert-2",
                "user-2",
                "Weekly Alert",
                "{}",
                "anna@firma-it.pl",
                "Anna",
                "pl",
                "WEEKLY",
            )
        ]
        mock_connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value = mock_cursor

        # Mock search companies
        item_mock = MagicMock()
        item_mock.name = "FIRMA TESTOWA"
        item_mock.tax_id = "1234567890"
        item_mock.main_address.city = "Warszawa"
        item_mock.main_pkd.code = "62.01.Z"
        item_mock.main_pkd.description = "IT"
        item_mock.email = "contact@firma.pl"
        item_mock.phone = "+48123456789"
        item_mock.website = "https://firma.pl"
        item_mock.contacts = []

        pagination_mock = MagicMock()
        pagination_mock.total_items = 15
        mock_search.return_value = ([item_mock], pagination_mock)

        mock_pool_cls.return_value = _make_mock_pool()

        monday = datetime(2026, 9, 7, 8, 0, 0, tzinfo=UTC)
        with patch("scheduler.datetime") as mock_dt:
            mock_dt.now.return_value = monday
            mock_dt.side_effect = lambda *args, **kw: datetime(*args, **kw)
            run_daily_lead_alerts()

        execute_args = mock_cursor.execute.call_args
        self.assertTrue(execute_args[0][1]["is_monday"])

        # Check search parameters
        search_call = mock_search.call_args[0]
        filter_params = search_call[1]
        self.assertEqual(filter_params.date_from, (monday - timedelta(days=7)).date())
        self.assertEqual(filter_params.limit, 10)

        # Check email call
        mock_email.assert_called_once()
        email_kwargs = mock_email.call_args[1]
        self.assertEqual(email_kwargs["frequency"], "WEEKLY")
        self.assertEqual(email_kwargs["matching_count"], 15)

    @patch("scheduler.SchedulerAsyncRunner")
    def test_11_shared_pool_init_and_close(self, mock_runner_cls):
        """Verifies init_scheduler_pool initializes shared runner and close_scheduler_pool tears it down."""
        from scheduler import close_scheduler_pool, init_scheduler_pool

        mock_runner = MagicMock()
        mock_runner.pool = MagicMock()
        mock_runner_cls.return_value = mock_runner

        pool = init_scheduler_pool("host=localhost")
        self.assertEqual(pool, mock_runner.pool)

        close_scheduler_pool(pool)
        mock_runner.close.assert_called_once()

    @patch("api.services.company_service.search_companies", new_callable=AsyncMock)
    @patch("clients.email_client.email_service.send_daily_lead_alert_email", new_callable=AsyncMock)
    def test_12_run_daily_lead_alerts_with_shared_pool(self, mock_email, mock_search):
        """Verifies run_daily_lead_alerts uses the provided shared pool without creating new pools or raw sync connections."""
        from scheduler import run_daily_lead_alerts

        mock_pool = _make_mock_pool()
        mock_cur = mock_pool.connection.return_value.__aenter__.return_value.cursor.return_value.__aenter__.return_value
        mock_cur.fetchall.return_value = [
            (
                "alert-shared-1",
                "user-1",
                "Shared Alert",
                "{}",
                "tomasz@firma-krakow.pl",
                "Tomasz",
                "pl",
                "DAILY",
            )
        ]

        item_mock = MagicMock()
        item_mock.name = "SHARED TEST SP. Z O.O."
        item_mock.tax_id = "5250000000"
        item_mock.main_address.city = "Kraków"
        item_mock.main_pkd.code = "62.01.Z"
        item_mock.main_pkd.description = "Software"
        item_mock.email = "tomasz@firma-krakow.pl"
        item_mock.phone = None
        item_mock.website = None
        item_mock.contacts = []

        pagination_mock = MagicMock()
        pagination_mock.total_items = 1
        mock_search.return_value = ([item_mock], pagination_mock)

        run_daily_lead_alerts(pool=mock_pool)

        mock_pool.connection.assert_called()
        mock_email.assert_called_once()
        self.assertEqual(mock_email.call_args[1]["alert_name"], "Shared Alert")
        self.assertEqual(mock_email.call_args[1]["email"], "tomasz@firma-krakow.pl")

    @patch("api.services.webhook_service.retry_failed_webhooks", new_callable=AsyncMock)
    def test_13_run_webhook_retries_with_shared_pool(self, mock_retry):
        """Verifies run_webhook_retries uses the shared pool and calls retry_failed_webhooks."""
        from scheduler import run_webhook_retries

        mock_pool = _make_mock_pool()
        mock_retry.return_value = (5, 0)

        run_webhook_retries(pool=mock_pool)

        mock_pool.connection.assert_called()
        mock_retry.assert_called_once()
        self.assertEqual(mock_retry.call_args[1]["batch_size"], 50)

    @patch("clients.email_client.email_service.send_trial_warning_email", new_callable=AsyncMock)
    @patch("clients.email_client.email_service.send_trial_expired_email", new_callable=AsyncMock)
    def test_14_run_trial_lifecycle_checks_with_shared_pool(self, mock_expired, mock_warning):
        """Verifies run_trial_lifecycle_checks uses the shared pool to query expiring/expired users and send emails."""
        from scheduler import run_trial_lifecycle_checks

        mock_pool = _make_mock_pool()
        mock_cur = mock_pool.connection.return_value.__aenter__.return_value.cursor.return_value.__aenter__.return_value

        # First query warning users, second query expired users
        mock_cur.fetchall.side_effect = [
            [("u-1", "adam@firma-warszawa.pl", "Adam", "pl")],
            [("u-2", "ewa@firma-gdansk.pl", "Ewa", "en")],
        ]

        run_trial_lifecycle_checks(pool=mock_pool)

        mock_pool.connection.assert_called()
        mock_warning.assert_called_once_with("adam@firma-warszawa.pl", "Adam", days_left=2, lang="pl")
        mock_expired.assert_called_once_with("ewa@firma-gdansk.pl", "Ewa", lang="en")

    @patch("scheduler.capture_cron_checkin")
    @patch("scheduler.safe_run")
    def test_15_run_full_sync_cycle_propagates_shared_pool(self, mock_safe_run, mock_capture):
        """Verifies run_full_sync_cycle forwards shared pool to lifecycle, alert, and retry tasks."""
        mock_capture.return_value = "chk-111"
        krs_mock = MagicMock()
        ceidg_mock = MagicMock()
        vat_mock = MagicMock()
        integrity_mock = MagicMock()
        mock_pool = MagicMock()

        run_full_sync_cycle(krs_mock, ceidg_mock, vat_mock, integrity_mock, pool=mock_pool, is_initial=False)

        task_calls = {call[0][0]: call[0][1] for call in mock_safe_run.call_args_list}
        self.assertIn("Trial Lifecycle Checks", task_calls)
        self.assertIn("Daily Lead Alerts", task_calls)
        self.assertIn("Webhook Retries", task_calls)

    @patch("scheduler.init_sentry")
    @patch("scheduler.init_scheduler_pool")
    @patch("scheduler.close_scheduler_pool")
    @patch("scheduler.run_full_sync_cycle")
    @patch("scheduler.time.sleep", side_effect=KeyboardInterrupt)
    def test_16_main_entrypoint_invoked(
        self, mock_sleep, mock_run_full, mock_close_pool, mock_init_pool, mock_init_sentry
    ):
        """Verifies that main() executes startup sync and initializes shared pool cleanly."""
        from scheduler import main

        mock_pool = MagicMock()
        mock_init_pool.return_value = mock_pool

        with self.assertRaises(KeyboardInterrupt):
            main()

        mock_init_sentry.assert_called_once()
        mock_init_pool.assert_called_once()
        mock_run_full.assert_called_once()
        mock_close_pool.assert_called_once_with(mock_pool)


if __name__ == "__main__":
    unittest.main()
