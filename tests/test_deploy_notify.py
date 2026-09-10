"""
Unit tests for CI/CD Deployment Notification Dispatcher (scripts/deploy_notify.py).
"""

import json
import os
import unittest
from unittest.mock import MagicMock, patch

from scripts.deploy_notify import send_deployment_notifications


class TestDeployNotify(unittest.TestCase):
    """Test suite for backend deployment Slack notifications."""

    @patch("urllib.request.urlopen")
    def test_01_successful_deployment_notification(self, mock_urlopen):
        """Verify successful production deployment payload contains backend engine icon ⚙️ and green badge."""
        mock_response = MagicMock()
        mock_response.status = 200
        mock_urlopen.return_value.__enter__.return_value = mock_response

        env = {
            "JOB_STATUS": "success",
            "BRANCH_NAME": "main",
            "REPO_NAME": "damdata-io/damdata",
            "COMMIT_ID": "abcdef1234567890",
            "COMMIT_MSG": "feat: optimize pipeline performance",
            "AUTHOR_NAME": "developer",
            "RUN_URL": "https://github.com/damdata-io/damdata/actions/runs/123",
            "SLACK_WEBHOOK_PROD": "https://hooks.slack.com/services/T00/B00/X00",
        }
        with patch.dict(os.environ, env, clear=True):
            send_deployment_notifications()

        self.assertTrue(mock_urlopen.called)
        req = mock_urlopen.call_args[0][0]
        payload = json.loads(req.data.decode("utf-8"))

        self.assertIn("⚙️ Backend Deployed to Hetzner VPS (Production)", payload["text"])
        attachment = payload["attachments"][0]
        self.assertEqual(attachment["color"], "#10B981")
        self.assertEqual(attachment["title"], "⚙️ Backend Deployed to Hetzner VPS (Production)")
        self.assertEqual(attachment["footer"], "DamData CI/CD • Backend Engine")

        status_field = next(f for f in attachment["fields"] if f["title"] == "Status")
        self.assertEqual(status_field["value"], "✅ `Deployed Successfully`")

    @patch("urllib.request.urlopen")
    def test_02_failed_deployment_notification(self, mock_urlopen):
        """Verify failed deployment payload contains failure icon ⚙️❌ and red badge."""
        mock_response = MagicMock()
        mock_response.status = 200
        mock_urlopen.return_value.__enter__.return_value = mock_response

        env = {
            "JOB_STATUS": "failure",
            "BRANCH_NAME": "main",
            "REPO_NAME": "damdata-io/damdata",
            "COMMIT_ID": "abcdef1234567890",
            "COMMIT_MSG": "fix: broken migration",
            "AUTHOR_NAME": "developer",
            "SLACK_WEBHOOK_PROD": "https://hooks.slack.com/services/T00/B00/X00",
        }
        with patch.dict(os.environ, env, clear=True):
            send_deployment_notifications()

        self.assertTrue(mock_urlopen.called)
        req = mock_urlopen.call_args[0][0]
        payload = json.loads(req.data.decode("utf-8"))

        self.assertIn("⚙️❌ Backend Deployment FAILED (Production)", payload["text"])
        attachment = payload["attachments"][0]
        self.assertEqual(attachment["color"], "#EF4444")
        self.assertEqual(attachment["title"], "⚙️❌ Backend Deployment FAILED (Production)")

        status_field = next(f for f in attachment["fields"] if f["title"] == "Status")
        self.assertEqual(status_field["value"], "🚨 `Deployment Failed`")

    @patch("urllib.request.urlopen")
    def test_03_no_webhook_skips_dispatch(self, mock_urlopen):
        """Verify that missing webhook gracefully returns without sending."""
        env = {
            "JOB_STATUS": "success",
            "BRANCH_NAME": "main",
        }
        with patch.dict(os.environ, env, clear=True):
            send_deployment_notifications()

        self.assertFalse(mock_urlopen.called)
