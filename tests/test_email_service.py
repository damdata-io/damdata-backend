"""
Unit and Integration Tests for Transactional Email Service and Password Reset Flows.
"""

import unittest
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from api.database import get_db
from api.main import app
from api.security import create_access_token
from clients.email_client import EmailClient, email_service


class TestEmailService(unittest.IsolatedAsyncioTestCase):
    """Tests email templating, Resend API integration, and password reset."""

    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        self.email_client = EmailClient()
        self.test_email = "jan.kowalski@damdata.io"
        self.test_name = "Jan Kowalski"

    def tearDown(self):
        app.dependency_overrides.clear()

    async def test_01_send_email_dev_mock_mode(self):
        """Verifies that in dev mode (no RESEND_API_KEY), send_email gracefully returns mock status."""
        with patch.object(self.email_client.settings, "RESEND_API_KEY", None):
            res = await self.email_client.send_email(
                to=self.test_email,
                subject="Test Dev Email",
                html_content="<p>Hello World</p>",
            )
            self.assertEqual(res["status"], "mock_delivered")
            self.assertIn(self.test_email, res["recipients"])

    async def test_01b_send_email_skips_dummy_test_domains(self):
        """Verifies that send_email skips RFC test/dummy domains (e.g. example.com, test.com)."""
        with patch.object(self.email_client.settings, "RESEND_API_KEY", "re_mock_key"):
            res = await self.email_client.send_email(
                to="dummy.user@example.com",
                subject="Dummy Email",
                html_content="<p>Dummy</p>",
            )
            self.assertEqual(res["status"], "skipped")
            self.assertEqual(res["id"], "mock_test_domain_skipped")

    @patch("httpx.AsyncClient.post")
    async def test_02_send_email_live_resend_mock(self, mock_post):
        """Verifies that with RESEND_API_KEY, send_email sends POST to Resend API with Bearer token."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"id": "re_msg_123456789", "from": "contact@damdata.io"}
        mock_post.return_value = mock_resp

        with patch.object(self.email_client.settings, "RESEND_API_KEY", "re_test_key_abc"):
            res = await self.email_client.send_email(
                to=self.test_email,
                subject="Test Live Email",
                html_content="<p>Live Content</p>",
            )
            self.assertEqual(res["id"], "re_msg_123456789")
            mock_post.assert_called_once()
            call_kwargs = mock_post.call_args.kwargs
            self.assertEqual(call_kwargs["headers"]["Authorization"], "Bearer re_test_key_abc")
            self.assertEqual(call_kwargs["json"]["to"], [self.test_email])
            self.assertEqual(call_kwargs["json"]["subject"], "Test Live Email")

    async def test_03_send_welcome_email_template(self):
        """Verifies welcome email renders recipient name, trial benefits, and API key."""
        with patch.object(email_service, "send_email", new_callable=AsyncMock) as mock_send:
            mock_send.return_value = {"id": "msg_welcome"}

            await email_service.send_welcome_email(
                email=self.test_email,
                full_name=self.test_name,
                api_key="dam_live_secretkey123",
            )

            mock_send.assert_called_once()
            kwargs = mock_send.call_args.kwargs
            self.assertEqual(kwargs["to"], self.test_email)
            self.assertIn("Witaj w DamData", kwargs["subject"])
            self.assertIn("Jan Kowalski", kwargs["html_content"])
            self.assertIn("dam_live_secretkey123", kwargs["html_content"])
            self.assertIn("7-dniowy darmowy pakiet TRIAL", kwargs["html_content"])

    async def test_04_send_ticket_confirmation_and_admin_alert(self):
        """Verifies ticket confirmation to customer and admin notification with AI reply."""
        with patch.object(email_service, "send_email", new_callable=AsyncMock) as mock_send:
            mock_send.return_value = {"id": "msg_ticket"}

            # Customer confirmation
            await email_service.send_ticket_confirmation(
                email=self.test_email,
                ticket_number=105,
                subject="Pytanie o fakturę VAT",
                message="Dzień dobry, czy wystawiacie faktury VAT z UE?",
            )
            self.assertEqual(mock_send.call_count, 1)
            cust_kwargs = mock_send.call_args.kwargs
            self.assertEqual(cust_kwargs["to"], self.test_email)
            self.assertIn("#105", cust_kwargs["subject"])
            self.assertIn("Pytanie o fakturę VAT", cust_kwargs["html_content"])

            # Admin alert
            await email_service.send_admin_new_ticket_alert(
                ticket_number=105,
                customer_email=self.test_email,
                customer_name=self.test_name,
                subject="Pytanie o fakturę VAT",
                message="Dzień dobry, czy wystawiacie faktury VAT z UE?",
                ai_suggested_reply="Tak, wystawiamy faktury VAT UE dla wszystkich aktywnych płatników.",
            )
            self.assertEqual(mock_send.call_count, 2)
            admin_kwargs = mock_send.call_args.kwargs
            self.assertIn("#105", admin_kwargs["subject"])
            self.assertIn("Sugerowana odpowiedź Asystenta AI", admin_kwargs["html_content"])

    async def test_05_send_staff_reply_and_password_reset(self):
        """Verifies staff resolution email and password reset template."""
        with patch.object(email_service, "send_email", new_callable=AsyncMock) as mock_send:
            mock_send.return_value = {"id": "msg_reply"}

            # Staff reply
            await email_service.send_ticket_reply_to_customer(
                email=self.test_email,
                ticket_number=105,
                subject="Pytanie o fakturę VAT",
                staff_reply="Fakturę pobierzesz w zakładce Billing!",
            )
            mock_send.assert_called_once()
            reply_kwargs = mock_send.call_args.kwargs
            self.assertIn("Fakturę pobierzesz w zakładce Billing!", reply_kwargs["html_content"])

            # Password reset
            await email_service.send_password_reset_email(
                email=self.test_email,
                reset_token="jwt_secure_reset_token_xyz",
            )
            self.assertEqual(mock_send.call_count, 2)
            reset_kwargs = mock_send.call_args.kwargs
            self.assertIn("reset-password?token=jwt_secure_reset_token_xyz", reset_kwargs["html_content"])

    def test_06_auth_forgot_and_reset_password_endpoints(self):
        """Verifies forgot-password and reset-password HTTP endpoints."""
        mock_db = MagicMock()
        mock_db.commit = AsyncMock()
        mock_cursor = AsyncMock()
        mock_db.cursor.return_value.__aenter__.return_value = mock_cursor

        user_uuid = uuid.uuid4()
        # Mock user exists for forgot-password (id, preferred_language)
        mock_cursor.fetchone.return_value = (user_uuid, "pl")

        app.dependency_overrides[get_db] = lambda: mock_db

        with patch.object(email_service, "send_password_reset_email", new_callable=AsyncMock) as mock_reset_email:
            mock_reset_email.return_value = {"id": "msg_reset"}

            # 1. Request forgot-password
            resp = self.client.post(
                "/api/v1/auth/forgot-password",
                json={"email": "jan.kowalski@example.com"},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertIn("message", resp.json())

            # 2. Reset password with valid token
            valid_token = create_access_token({"sub": str(user_uuid), "type": "pwd_reset"})
            mock_cursor.fetchone.return_value = (user_uuid,)  # Update succeeded

            reset_resp = self.client.post(
                "/api/v1/auth/reset-password",
                json={"token": valid_token, "new_password": "NewSecurePassword123!"},
            )
            self.assertEqual(reset_resp.status_code, 200)
            self.assertIn("successfully reset", reset_resp.json()["message"])

            # Verify that existing refresh tokens were invalidated
            executed_queries = [call.args[0] for call in mock_cursor.execute.call_args_list]
            self.assertTrue(
                any("DELETE FROM refresh_tokens WHERE user_id" in q for q in executed_queries),
                "Expected refresh_tokens to be invalidated upon password reset",
            )

            # 3. Reset password with invalid token
            bad_resp = self.client.post(
                "/api/v1/auth/reset-password",
                json={"token": "invalid_corrupted_token", "new_password": "NewSecurePassword123!"},
            )
            self.assertEqual(bad_resp.status_code, 400)

    async def test_07_trial_lifecycle_templates_and_unsubscribe_links(self):
        """Verifies trial lifecycle emails render proper copy and 1-click unsubscribe links."""
        with patch.object(email_service, "send_email", new_callable=AsyncMock) as mock_send:
            mock_send.return_value = {"id": "msg_trial"}

            # 1. 48h warning
            await email_service.send_trial_warning_email(
                email=self.test_email,
                full_name=self.test_name,
                days_left=2,
            )
            self.assertEqual(mock_send.call_count, 1)
            warn_args = mock_send.call_args.kwargs
            self.assertIn("kończy się za 48h", warn_args["subject"])
            self.assertIn("/unsubscribe?token=", warn_args["html_content"])

            # 2. Trial expired
            await email_service.send_trial_expired_email(
                email=self.test_email,
                full_name=self.test_name,
            )
            self.assertEqual(mock_send.call_count, 2)
            exp_args = mock_send.call_args.kwargs
            self.assertIn("wygasł", exp_args["subject"])
            self.assertIn("/unsubscribe?token=", exp_args["html_content"])

            # 3. Weekly digest
            await email_service.send_weekly_market_digest(
                email=self.test_email,
                companies_count=5210,
                sample_leads=[{"name": "Nova Sp. z o.o.", "city": "Warszawa", "pkd_code": "62.01.Z"}],
            )
            self.assertEqual(mock_send.call_count, 3)
            digest_args = mock_send.call_args.kwargs
            self.assertIn("5,210", digest_args["subject"])
            self.assertIn("Nova Sp. z o.o.", digest_args["html_content"])

    def test_08_newsletter_subscribe_and_unsubscribe_endpoints(self):
        """Verifies newsletter subscribe and 1-click unsubscribe API endpoints."""
        mock_db = MagicMock()
        mock_db.commit = AsyncMock()
        mock_cursor = AsyncMock()
        mock_db.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_cursor.fetchone.return_value = (uuid.uuid4(),)

        app.dependency_overrides[get_db] = lambda: mock_db

        with (
            patch.object(email_service, "send_newsletter_welcome_email", new_callable=AsyncMock) as mock_nl_welcome,
            patch.object(email_service, "send_waitlist_early_access_email", new_callable=AsyncMock) as mock_wl_welcome,
        ):
            mock_nl_welcome.return_value = {"id": "msg_nl"}
            mock_wl_welcome.return_value = {"id": "msg_wl"}

            # 1. Subscribe to generic newsletter
            sub_resp = self.client.post(
                "/api/v1/newsletter/subscribe",
                json={"email": "newsletter.fan@example.com", "source": "LANDING_PAGE"},
            )
            self.assertEqual(sub_resp.status_code, 201)
            self.assertIn("zapisany", sub_resp.json()["message"])
            mock_nl_welcome.assert_called_once_with(email="newsletter.fan@example.com")
            # Verify users marketing_opt_in was synchronized
            executed_queries = [call[0][0] for call in mock_cursor.execute.call_args_list]
            self.assertTrue(any("UPDATE users" in q and "marketing_opt_in = TRUE" in q for q in executed_queries))

            # 2. Subscribe to Czechia waitlist
            wl_resp = self.client.post(
                "/api/v1/newsletter/subscribe",
                json={"email": "czechia.lead@example.com", "source": "WAITLIST_CZ"},
            )
            self.assertEqual(wl_resp.status_code, 201)
            self.assertIn("rabatowy 30%", wl_resp.json()["message"])
            mock_wl_welcome.assert_called_once_with(email="czechia.lead@example.com", source="WAITLIST_CZ")

            # 3. 1-Click Unsubscribe via GET link with valid token
            from api.security import generate_unsubscribe_token

            unsub_token = generate_unsubscribe_token("newsletter.fan@example.com")
            unsub_resp = self.client.get(f"/api/v1/newsletter/unsubscribe?token={unsub_token}")
            self.assertEqual(unsub_resp.status_code, 200)
            self.assertIn("wypisany", unsub_resp.json()["message"])

            # 4. 1-Click Unsubscribe with invalid token
            bad_unsub = self.client.get("/api/v1/newsletter/unsubscribe?token=fake_invalid_token")
            self.assertEqual(bad_unsub.status_code, 400)

    async def test_09_multilingual_templates_en(self):
        """Verifies that lang='en' generates English subjects, body content, and footers."""
        with patch.object(email_service, "send_email", new_callable=AsyncMock) as mock_send:
            mock_send.return_value = {"id": "msg_en"}

            # Welcome EN
            await email_service.send_welcome_email(
                email="john.smith@company.com",
                full_name="John Smith",
                api_key="dam_live_key_en",
                lang="en",
            )
            en_welcome = mock_send.call_args.kwargs
            self.assertIn("Welcome to DamData", en_welcome["subject"])
            self.assertIn("All rights reserved", en_welcome["html_content"])
            self.assertIn("dam_live_key_en", en_welcome["html_content"])

            # Trial Warning EN
            await email_service.send_trial_warning_email(
                email="john.smith@company.com",
                full_name="John Smith",
                days_left=2,
                lang="en",
            )
            en_warn = mock_send.call_args.kwargs
            self.assertIn("DamData Free Trial ends in 2 days", en_warn["subject"])
            self.assertIn("1-Click Unsubscribe", en_warn["html_content"])

            # Trial Expired EN
            await email_service.send_trial_expired_email(
                email="john.smith@company.com",
                full_name="John Smith",
                lang="en",
            )
            en_exp = mock_send.call_args.kwargs
            self.assertIn("Trial has expired", en_exp["subject"])
            self.assertIn("Activate Subscription", en_exp["html_content"])

    async def test_10_footer_copyright_renders_current_year(self):
        """Verifies that the HTML base template renders the current year copyright notice instead of VERSION."""
        current_year = datetime.now(UTC).year

        # Polish footer template
        pl_html = self.email_client._get_base_template(
            title="Tytuł",
            preheader="Preheader",
            body_html="<p>Treść</p>",
            lang="pl",
        )
        self.assertIn(f"© {current_year} DamData (damdata.io). Wszelkie prawa zastrzeżone.", pl_html)
        self.assertNotIn(f"© {self.email_client.settings.VERSION} DamData", pl_html)

        # English footer template
        en_html = self.email_client._get_base_template(
            title="Title",
            preheader="Preheader",
            body_html="<p>Body</p>",
            lang="en",
        )
        self.assertIn(f"© {current_year} DamData (damdata.io). All rights reserved.", en_html)
        self.assertNotIn(f"© {self.email_client.settings.VERSION} DamData", en_html)


if __name__ == "__main__":
    unittest.main()
