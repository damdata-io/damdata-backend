import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from scheduler import calculate_next_run, capture_cron_checkin, run_full_sync_cycle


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


if __name__ == "__main__":
    unittest.main()
