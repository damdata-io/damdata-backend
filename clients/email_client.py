"""
Transactional Email Service client integrating with Resend REST API.
Provides asynchronous, resilient email delivery for User Onboarding,
Support Ticket Confirmations, Helpdesk Alerts, and Password Resets.
"""

import html
import logging
from typing import Any

import httpx

from api.config import get_settings

logger = logging.getLogger("damdata.email")


DUMMY_TEST_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "test.com",
    "test.org",
    "test.pl",
    "sample.com",
    "sample.org",
    "localhost",
    "invalid",
    "mock.com",
    "temp.com",
    "placeholder.com",
}


def is_dummy_test_email(email: str) -> bool:
    """Checks if an email address belongs to a reserved or dummy testing domain."""
    if not email or "@" not in email:
        return True
    domain = email.split("@")[-1].strip().lower()
    return (
        domain in DUMMY_TEST_DOMAINS
        or domain.endswith(".example")
        or domain.endswith(".test")
        or domain.endswith(".invalid")
        or domain.endswith(".localhost")
    )


class EmailClient:
    """High-performance asynchronous email client powered by Resend."""

    def __init__(self):
        self.settings = get_settings()
        self.resend_url = "https://api.resend.com/emails"

    def _get_base_template(
        self,
        title: str,
        preheader: str,
        body_html: str,
        cta_text: str | None = None,
        cta_url: str | None = None,
        unsubscribe_url: str | None = None,
    ) -> str:
        """Wraps email body in a modern, responsive HTML container matching DamData branding."""
        cta_button_html = ""
        if cta_text and cta_url:
            cta_button_html = f"""
            <div style="margin: 32px 0; text-align: center;">
                <a href="{cta_url}" target="_blank" style="display: inline-block; background: linear-gradient(135deg, #14b8a6 0%, #06b6d4 100%); color: #09090b; font-size: 14px; font-weight: 700; text-decoration: none; padding: 14px 32px; border-radius: 12px; box-shadow: 0 4px 14px rgba(20, 184, 166, 0.35);">
                    {html.escape(cta_text)}
                </a>
            </div>
            """

        unsubscribe_html = ""
        if unsubscribe_url:
            unsubscribe_html = f"""
            <div style="margin-top: 10px; font-size: 10px; color: #475569;">
                Otrzymujesz tę wiadomość, ponieważ zarejestrowałeś konto lub zapisałeś się na raporty DamData.<br>
                Nie chcesz otrzymywać tych powiadomień? <a href="{unsubscribe_url}" target="_blank" style="color: #94a3b8; text-decoration: underline;">Wypisz się jednym kliknięciem</a>.
            </div>
            """

        return f"""<!DOCTYPE html>
<html lang="pl">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{html.escape(title)}</title>
    <!--[if mso]>
    <style type="text/css">
        body, table, td {{font-family: Arial, Helvetica, sans-serif !important;}}
    </style>
    <![endif]-->
</head>
<body style="margin: 0; padding: 0; background-color: #0b0f19; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; color: #e2e8f0; line-height: 1.6;">
    <div style="display: none; max-height: 0; overflow: hidden; opacity: 0; font-size: 1px; color: #0b0f19;">
        {html.escape(preheader)}
    </div>

    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color: #0b0f19; width: 100%;">
        <tr>
            <td align="center" style="padding: 40px 16px;">
                <!-- Main Card -->
                <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width: 580px; background-color: #131b2e; border: 1px solid #1e293b; border-radius: 20px; overflow: hidden; box-shadow: 0 20px 40px rgba(0, 0, 0, 0.5);">
                    <!-- Brand Top Bar -->
                    <tr>
                        <td style="background: linear-gradient(90deg, #14b8a6 0%, #06b6d4 50%, #3b82f6 100%); height: 4px;"></td>
                    </tr>
                    <!-- Header -->
                    <tr>
                        <td style="padding: 32px 36px 20px; text-align: left; border-bottom: 1px solid #1e293b;">
                            <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                                <tr>
                                    <td>
                                        <div style="font-size: 22px; font-weight: 800; color: #ffffff; letter-spacing: -0.5px;">
                                            Dam<span style="color: #2dd4bf;">Data</span>
                                        </div>
                                        <div style="font-size: 11px; font-weight: 600; color: #94a3b8; text-transform: uppercase; letter-spacing: 1px; margin-top: 2px;">
                                            CEE Business Intelligence & API
                                        </div>
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>
                    <!-- Content Body -->
                    <tr>
                        <td style="padding: 32px 36px 24px; font-size: 14px; color: #cbd5e1;">
                            {body_html}
                            {cta_button_html}
                        </td>
                    </tr>
                    <!-- Footer -->
                    <tr>
                        <td style="padding: 24px 36px; background-color: #0d1322; border-top: 1px solid #1e293b; font-size: 11px; color: #64748b; text-align: center; line-height: 1.5;">
                            <div>© {html.escape(str(self.settings.VERSION))} DamData (damdata.io). Wszelkie prawa zastrzeżone.</div>
                            <div style="margin-top: 6px;">
                                Masz pytania? Napisz do nas: <a href="mailto:{html.escape(self.settings.ADMIN_NOTIFICATION_EMAIL)}" style="color: #2dd4bf; text-decoration: none;">{html.escape(self.settings.ADMIN_NOTIFICATION_EMAIL)}</a>
                            </div>
                            <div style="margin-top: 8px; font-size: 10px; color: #475569;">
                                Ta wiadomość została wygenerowana automatycznie przez platformę DamData.
                            </div>
                            {unsubscribe_html}
                        </td>
                    </tr>
                </table>
            </td>
        </tr>
    </table>
</body>
</html>
"""

    async def send_email(
        self,
        to: str | list[str],
        subject: str,
        html_content: str,
        text_content: str | None = None,
        reply_to: str | None = None,
    ) -> dict[str, Any]:
        """
        Sends an email via Resend API or gracefully logs in development/mock mode.
        """
        if not self.settings.EMAIL_ENABLED:
            logger.info("Emails are disabled via EMAIL_ENABLED=False setting.")
            return {"id": "mock_disabled", "status": "disabled"}

        recipients = [to] if isinstance(to, str) else to
        api_key = self.settings.RESEND_API_KEY

        # Filter out dummy/test recipients to prevent Resend API 422 rejection
        valid_recipients = [r for r in recipients if not is_dummy_test_email(r)]
        if not valid_recipients:
            logger.info(
                "ℹ️ [Email Skipped - Test Domain] All recipients are dummy test addresses: %s",
                recipients,
            )
            return {"id": "mock_test_domain_skipped", "status": "skipped", "recipients": recipients}
        recipients = valid_recipients

        # Dev / Mock Mode when RESEND_API_KEY is not configured
        if not api_key:
            logger.info(
                "📧 [Email Client - Dev Mode] To: %s | Subject: '%s' | (Set RESEND_API_KEY to send live emails)",
                recipients,
                subject,
            )
            return {"id": "mock_dev_id", "status": "mock_delivered", "recipients": recipients}

        payload: dict[str, Any] = {
            "from": self.settings.EMAIL_FROM,
            "to": recipients,
            "subject": subject,
            "html": html_content,
        }
        if text_content:
            payload["text"] = text_content
        if reply_to:
            payload["reply_to"] = reply_to

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(self.resend_url, json=payload, headers=headers)
                if response.status_code in (200, 201):
                    data = response.json()
                    logger.info("✅ [Email Sent] ID: %s to %s", data.get("id"), recipients)
                    return data
                elif response.status_code == 422:
                    logger.warning(
                        "⚠️ [Resend Validation Warning] Status 422 for %s: %s",
                        recipients,
                        response.text,
                    )
                    return {"error": response.text, "status_code": 422}
                else:
                    logger.error(
                        "❌ [Resend API Error] Status %d: %s",
                        response.status_code,
                        response.text,
                    )
                    return {"error": response.text, "status_code": response.status_code}
        except Exception as err:
            logger.error("❌ [Email Dispatch Exception] Failed to send to %s: %s", recipients, err)
            return {"error": str(err), "status": "failed"}

    async def send_welcome_email(self, email: str, full_name: str, api_key: str | None = None) -> dict[str, Any]:
        """Sends welcome onboarding email with Trial information and primary API key."""
        frontend_url = self.settings.FRONTEND_URL.rstrip("/")
        name_clean = html.escape(full_name or "Użytkowniku")

        api_key_section = ""
        if api_key:
            api_key_section = f"""
            <div style="margin: 24px 0; background-color: #0b0f19; border: 1px solid #1e293b; border-radius: 12px; padding: 16px;">
                <div style="font-size: 11px; font-weight: 700; color: #2dd4bf; text-transform: uppercase; letter-spacing: 0.5px;">Twój Główny Klucz API (X-API-Key):</div>
                <div style="font-family: monospace; font-size: 13px; color: #ffffff; margin-top: 6px; word-break: break-all; background: #131b2e; padding: 8px 12px; border-radius: 8px; border: 1px solid #334155;">
                    {html.escape(api_key)}
                </div>
                <div style="font-size: 11px; color: #94a3b8; margin-top: 6px;">
                    Zachowaj ten klucz w bezpiecznym miejscu. Nigdy nie udostępniaj go w publicznym kodzie.
                </div>
            </div>
            """

        body = f"""
        <h2 style="font-size: 20px; font-weight: 700; color: #ffffff; margin-top: 0; margin-bottom: 16px;">
            Witaj w DamData, {name_clean}! 👋
        </h2>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            Dziękujemy za dołączenie do platformy. Twój <strong>7-dniowy darmowy pakiet TRIAL</strong> został pomyślnie aktywowany!
        </p>
        <div style="background-color: #1e293b; border-radius: 12px; padding: 18px 20px; margin: 20px 0;">
            <div style="font-weight: 700; color: #ffffff; margin-bottom: 8px;">Co zyskujesz w ramach pakietu próbnego:</div>
            <ul style="margin: 0; padding-left: 20px; color: #cbd5e1; font-size: 13px; line-height: 1.8;">
                <li><strong>50 darmowych leadów</strong> w pełnej jakości danych (NIP, REGON, PKD, adresy),</li>
                <li>Dostęp do wyszukiwarki firm z rejestrów <strong>CEIDG i KRS</strong>,</li>
                <li>Weryfikację statusu płatników <strong>Białej Listy VAT</strong>,</li>
                <li>Dostęp do deweloperskiego <strong>REST API</strong> i webhooków.</li>
            </ul>
        </div>
        {api_key_section}
        <p style="color: #94a3b8; font-size: 13px; line-height: 1.6;">
            Możesz od razu zalogować się do swojego panelu, filtrować najświeższe rejestracje i pobrać pierwszy eksport Excel/CSV.
        </p>
        """

        html_content = self._get_base_template(
            title="Witaj w DamData – Twój 7-Dniowy Trial i Klucz API",
            preheader="Twój 7-dniowy pakiet próbny oraz klucz API DamData są gotowe!",
            body_html=body,
            cta_text="Przejdź do Panelu Klienta",
            cta_url=f"{frontend_url}/dashboard",
        )

        return await self.send_email(
            to=email,
            subject="🚀 Witaj w DamData! Twój 7-Dniowy Trial i Klucz API",
            html_content=html_content,
        )

    async def send_ticket_confirmation(
        self,
        email: str,
        ticket_number: int,
        subject: str,
        message: str,
    ) -> dict[str, Any]:
        """Sends ticket creation confirmation to the customer."""
        frontend_url = self.settings.FRONTEND_URL.rstrip("/")
        subj_clean = html.escape(subject)
        msg_clean = html.escape(message).replace("\n", "<br>")

        body = f"""
        <h2 style="font-size: 18px; font-weight: 700; color: #ffffff; margin-top: 0; margin-bottom: 12px;">
            Potwierdzenie przyjęcia zgłoszenia #{ticket_number}
        </h2>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            Dziękujemy za kontakt. Twoje zgłoszenie zostało zarejestrowane w naszym systemie Helpdesk pod numerem:
        </p>
        <div style="display: inline-block; background-color: #0f2e2b; border: 1px solid #14b8a6; color: #2dd4bf; font-family: monospace; font-size: 14px; font-weight: 700; padding: 6px 14px; border-radius: 8px; margin-bottom: 20px;">
            Zgłoszenie #{ticket_number}
        </div>
        <div style="background-color: #0b0f19; border: 1px solid #1e293b; border-radius: 12px; padding: 18px; margin: 16px 0;">
            <div style="font-size: 11px; font-weight: 700; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 4px;">Temat:</div>
            <div style="font-size: 14px; font-weight: 600; color: #ffffff; margin-bottom: 12px;">{subj_clean}</div>
            <div style="font-size: 11px; font-weight: 700; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 4px;">Treść Twojej wiadomości:</div>
            <div style="font-size: 13px; color: #cbd5e1; line-height: 1.5;">{msg_clean}</div>
        </div>
        <p style="color: #94a3b8; font-size: 13px; line-height: 1.6;">
            Nasz zespół wsparcia technicznego zapozna się z Twoim pytaniem i odpowie na ten adres e-mail najszybciej jak to możliwe.
        </p>
        """

        html_content = self._get_base_template(
            title=f"Przyjęto zgłoszenie #{ticket_number}: {subj_clean}",
            preheader=f"Zarejestrowaliśmy Twoje zgłoszenie #{ticket_number}. Odpowiemy wkrótce.",
            body_html=body,
            cta_text="Przejdź do Helpdesku",
            cta_url=f"{frontend_url}/dashboard/support",
        )

        return await self.send_email(
            to=email,
            subject=f"📩 [DamData #{ticket_number}] Potwierdzenie zgłoszenia: {subj_clean}",
            html_content=html_content,
        )

    async def send_admin_new_ticket_alert(
        self,
        ticket_number: int,
        customer_email: str,
        customer_name: str | None,
        subject: str,
        message: str,
        ai_suggested_reply: str | None = None,
    ) -> dict[str, Any]:
        """Sends notification to staff/admin about incoming customer ticket with AI copilot suggested reply."""
        frontend_url = self.settings.FRONTEND_URL.rstrip("/")
        name_clean = html.escape(customer_name or "Gość")
        email_clean = html.escape(customer_email)
        subj_clean = html.escape(subject)
        msg_clean = html.escape(message).replace("\n", "<br>")

        ai_section = ""
        if ai_suggested_reply:
            ai_reply_clean = html.escape(ai_suggested_reply).replace("\n", "<br>")
            ai_section = f"""
            <div style="margin: 20px 0; background-color: #0b1f28; border: 1px solid #0284c7; border-radius: 12px; padding: 16px;">
                <div style="font-size: 11px; font-weight: 700; color: #38bdf8; text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 6px;">
                    🤖 Sugerowana odpowiedź Asystenta AI:
                </div>
                <div style="font-size: 13px; color: #e0f2fe; line-height: 1.5;">
                    {ai_reply_clean}
                </div>
            </div>
            """

        body = f"""
        <h2 style="font-size: 18px; font-weight: 700; color: #ffffff; margin-top: 0; margin-bottom: 12px;">
            🚨 Nowe zgłoszenie w Helpdesku #{ticket_number}
        </h2>
        <div style="background-color: #0b0f19; border: 1px solid #1e293b; border-radius: 12px; padding: 18px; margin: 16px 0;">
            <div style="font-size: 13px; margin-bottom: 6px;">
                <strong style="color: #94a3b8;">Klient:</strong> <span style="color: #ffffff;">{name_clean}</span> (&lt;<a href="mailto:{email_clean}" style="color: #2dd4bf; text-decoration: none;">{email_clean}</a>&gt;)
            </div>
            <div style="font-size: 13px; margin-bottom: 12px;">
                <strong style="color: #94a3b8;">Temat:</strong> <span style="color: #ffffff; font-weight: 600;">{subj_clean}</span>
            </div>
            <div style="font-size: 11px; font-weight: 700; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 4px;">Wiadomość:</div>
            <div style="font-size: 13px; color: #cbd5e1; line-height: 1.5; background: #131b2e; padding: 12px; border-radius: 8px; border: 1px solid #1e293b;">
                {msg_clean}
            </div>
        </div>
        {ai_section}
        """

        html_content = self._get_base_template(
            title=f"Nowy ticket #{ticket_number}: {subj_clean}",
            preheader=f"Zgłoszenie od {email_clean}: {subj_clean}",
            body_html=body,
            cta_text="Otwórz i Odpowiedz w Panelu",
            cta_url=f"{frontend_url}/dashboard/support",
        )

        admin_email = self.settings.ADMIN_NOTIFICATION_EMAIL
        return await self.send_email(
            to=admin_email,
            subject=f"🚨 [Helpdesk #{ticket_number}] Nowe zapytanie: {subj_clean} ({email_clean})",
            html_content=html_content,
            reply_to=customer_email,
        )

    async def send_ticket_reply_to_customer(
        self,
        email: str,
        ticket_number: int,
        subject: str,
        staff_reply: str,
    ) -> dict[str, Any]:
        """Sends staff reply / resolution to the customer."""
        frontend_url = self.settings.FRONTEND_URL.rstrip("/")
        subj_clean = html.escape(subject)
        reply_clean = html.escape(staff_reply).replace("\n", "<br>")

        body = f"""
        <h2 style="font-size: 18px; font-weight: 700; color: #ffffff; margin-top: 0; margin-bottom: 12px;">
            Odpowiedź na zgłoszenie #{ticket_number}
        </h2>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            Nasz zespół wsparcia DamData odpowiedział na Twoje zgłoszenie dotyczące: <strong>{subj_clean}</strong>.
        </p>
        <div style="background-color: #0b0f19; border: 1px solid #1e293b; border-radius: 12px; padding: 20px; margin: 16px 0;">
            <div style="font-size: 11px; font-weight: 700; color: #2dd4bf; text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 8px;">
                Odpowiedź zespołu DamData:
            </div>
            <div style="font-size: 14px; color: #ffffff; line-height: 1.6;">
                {reply_clean}
            </div>
        </div>
        <p style="color: #94a3b8; font-size: 13px; line-height: 1.6;">
            Jeśli potrzebujesz dalszej pomocy lub masz dodatkowe pytania, możesz odpowiedzieć bezpośrednio na tę wiadomość e-mail.
        </p>
        """

        html_content = self._get_base_template(
            title=f"Odpowiedź na zgłoszenie #{ticket_number}",
            preheader=f"Otrzymałeś odpowiedź na zgłoszenie #{ticket_number} od zespołu DamData.",
            body_html=body,
            cta_text="Przejdź do Panelu Helpdesk",
            cta_url=f"{frontend_url}/dashboard/support",
        )

        return await self.send_email(
            to=email,
            subject=f"💬 [DamData #{ticket_number}] Odpowiedź zespołu: {subj_clean}",
            html_content=html_content,
        )

    async def send_password_reset_email(self, email: str, reset_token: str) -> dict[str, Any]:
        """Sends password reset link to user."""
        frontend_url = self.settings.FRONTEND_URL.rstrip("/")
        reset_url = f"{frontend_url}/reset-password?token={reset_token}"

        body = f"""
        <h2 style="font-size: 18px; font-weight: 700; color: #ffffff; margin-top: 0; margin-bottom: 12px;">
            Resetowanie hasła w DamData 🔐
        </h2>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            Otrzymaliśmy prośbę o zresetowanie hasła dla Twojego konta przypisanego do adresu <strong>{html.escape(email)}</strong>.
        </p>
        <p style="margin-bottom: 24px; line-height: 1.6;">
            Kliknij poniższy przycisk, aby ustawić nowe, bezpieczne hasło:
        </p>
        <p style="font-size: 12px; color: #94a3b8; margin-top: 24px; line-height: 1.5;">
            Link jest ważny przez <strong>60 minut</strong>. Jeśli to nie Ty wysyłałeś prośbę o reset hasła, możesz bezpiecznie zignorować tę wiadomość – Twoje hasło pozostanie bez zmian.
        </p>
        """

        html_content = self._get_base_template(
            title="Resetowanie hasła – DamData",
            preheader="Instrukcja resetowania hasła do Twojego konta DamData.",
            body_html=body,
            cta_text="Zresetuj Hasło",
            cta_url=reset_url,
        )

        return await self.send_email(
            to=email,
            subject="🔑 Resetowanie hasła do Twojego konta DamData",
            html_content=html_content,
        )

    def get_unsubscribe_url(self, email: str) -> str:
        """Generates a secure 1-click unsubscribe URL for marketing and digest emails."""
        from api.security import generate_unsubscribe_token

        token = generate_unsubscribe_token(email)
        frontend_url = self.settings.FRONTEND_URL.rstrip("/")
        return f"{frontend_url}/unsubscribe?token={token}"

    async def send_trial_warning_email(self, email: str, full_name: str, days_left: int = 2) -> dict[str, Any]:
        """Sends a gentle 48h warning before Trial expiration with upgrade options."""
        frontend_url = self.settings.FRONTEND_URL.rstrip("/")
        name_clean = html.escape(full_name or "Partnerze")
        unsub_url = self.get_unsubscribe_url(email)

        body = f"""
        <h2 style="font-size: 18px; font-weight: 700; color: #ffffff; margin-top: 0; margin-bottom: 12px;">
            Twój darmowy Trial w DamData kończy się za {days_left} dni ⏳
        </h2>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            Cześć <strong>{name_clean}</strong>! Mamy nadzieję, że zdążyłeś przetestować wyszukiwarkę firm i pobrać pierwsze leady.
        </p>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            Przypominamy, że Twój 7-dniowy okres próbny dobiega końca. W tym czasie nasz system zindeksował ponad <strong>2 500+ nowych rejestracji w CEIDG i KRS</strong>.
        </p>
        <div style="background-color: #0b0f19; border: 1px solid #1e293b; border-radius: 12px; padding: 18px; margin: 16px 0;">
            <div style="font-weight: 700; color: #2dd4bf; margin-bottom: 6px;">Dlaczego warto przejść na plan płatny:</div>
            <ul style="margin: 0; padding-left: 20px; color: #cbd5e1; font-size: 13px; line-height: 1.8;">
                <li>Nieograniczone wyszukiwanie i nielimitowany podgląd danych,</li>
                <li>Nawet do <strong>10 000 eksportów leadów / miesiąc</strong>,</li>
                <li>Dostęp do deweloperskiego <strong>REST API i Webhooków w czasie rzeczywistym</strong>.</li>
            </ul>
        </div>
        <p style="color: #94a3b8; font-size: 13px; line-height: 1.6;">
            Wybierz plan dopasowany do potrzeb Twojego zespołu sprzedaży, aby nie stracić ciągłości strumienia leadów.
        </p>
        """

        html_content = self._get_base_template(
            title="Twój 7-Dniowy Trial DamData kończy się wkrótce",
            preheader=f"Zostały {days_left} dni darmowego dostępu do bazy firm DamData.",
            body_html=body,
            cta_text="Wybierz Plan w Panelu",
            cta_url=f"{frontend_url}/dashboard/billing",
            unsubscribe_url=unsub_url,
        )

        return await self.send_email(
            to=email,
            subject="⏳ [Ważne] Twój 7-dniowy pakiet próbny w DamData kończy się za 48h",
            html_content=html_content,
        )

    async def send_trial_expired_email(self, email: str, full_name: str) -> dict[str, Any]:
        """Sends notification that Trial has ended and keys have been paused."""
        frontend_url = self.settings.FRONTEND_URL.rstrip("/")
        name_clean = html.escape(full_name or "Partnerze")
        unsub_url = self.get_unsubscribe_url(email)

        body = f"""
        <h2 style="font-size: 18px; font-weight: 700; color: #ffffff; margin-top: 0; margin-bottom: 12px;">
            Twój pakiet próbny w DamData wygasł 🔒
        </h2>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            Cześć <strong>{name_clean}</strong>! Twój 7-dniowy okres darmowego dostępu dobiegł końca.
        </p>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            Twój klucz API oraz darmowe limity eksportu zostały tymczasowo wstrzymane. Twoje konto i zapisane filtry pozostają bezpieczne w systemie.
        </p>
        <div style="background-color: #0b0f19; border: 1px solid #1e293b; border-radius: 12px; padding: 18px; margin: 16px 0; text-align: center;">
            <div style="font-size: 14px; font-weight: 700; color: #ffffff; margin-bottom: 4px;">Aktywuj pakiet BASIC (99 zł) lub PRO (299 zł)</div>
            <div style="font-size: 12px; color: #94a3b8;">Natychmiastowe odblokowanie dostępu do całej bazy 49 500+ podmiotów.</div>
        </div>
        """

        html_content = self._get_base_template(
            title="Twój Trial DamData wygasł",
            preheader="Twój dostęp próbny wygasł. Wybierz plan, aby odblokować bazę firm.",
            body_html=body,
            cta_text="Aktywuj Subskrypcję",
            cta_url=f"{frontend_url}/dashboard/billing",
            unsubscribe_url=unsub_url,
        )

        return await self.send_email(
            to=email,
            subject="🔒 Twój Trial w DamData wygasł – Odblokuj pełny dostęp do bazy firm",
            html_content=html_content,
        )

    async def send_newsletter_welcome_email(self, email: str) -> dict[str, Any]:
        """Sends welcome email for new newsletter subscribers."""
        frontend_url = self.settings.FRONTEND_URL.rstrip("/")
        unsub_url = self.get_unsubscribe_url(email)

        body = """
        <h2 style="font-size: 18px; font-weight: 700; color: #ffffff; margin-top: 0; margin-bottom: 12px;">
            Witaj w Cotygodniowym Raporcie Rynku Firm CEE! 📊
        </h2>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            Dziękujemy za zapisanie się do darmowego biuletynu <strong>DamData</strong>.
        </p>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            W każdy poniedziałek o godzinie 8:00 rano otrzymasz na ten adres e-mail zwięzłe podsumowanie:
        </p>
        <div style="background-color: #0b0f19; border: 1px solid #1e293b; border-radius: 12px; padding: 18px; margin: 16px 0;">
            <ul style="margin: 0; padding-left: 20px; color: #cbd5e1; font-size: 13px; line-height: 1.8;">
                <li>Liczbę nowych firm zarejestrowanych w Polsce (CEIDG + KRS) w minionym tygodniu,</li>
                <li>Podział na najszybciej rosnące branże (IT, E-commerce, Budownictwo, Usługi),</li>
                <li>Darmową próbkę 10 zweryfikowanych leadów z Białej Listy VAT.</li>
            </ul>
        </div>
        """

        html_content = self._get_base_template(
            title="Witaj w biuletynie DamData",
            preheader="Będziesz otrzymywać darmowy poniedziałkowy raport nowych firm CEE.",
            body_html=body,
            cta_text="Przejdź do Wyszukiwarki Firm",
            cta_url=f"{frontend_url}/dashboard",
            unsubscribe_url=unsub_url,
        )

        return await self.send_email(
            to=email,
            subject="📊 Witaj w cotygodniowym Raporcie Nowych Firm CEE (DamData)",
            html_content=html_content,
        )

    async def send_weekly_market_digest(
        self,
        email: str,
        companies_count: int = 4850,
        sample_leads: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Sends weekly Monday market summary to active subscribers."""
        frontend_url = self.settings.FRONTEND_URL.rstrip("/")
        unsub_url = self.get_unsubscribe_url(email)

        leads_html = ""
        if sample_leads:
            rows = ""
            for lead in sample_leads[:5]:
                name = html.escape(str(lead.get("name", "Firma B2B"))[:45])
                city = html.escape(str(lead.get("city", "Polska")))
                pkd = html.escape(str(lead.get("pkd_code", "Działalność gospodarcza")))
                rows += f"""
                <tr style="border-bottom: 1px solid #1e293b;">
                    <td style="padding: 10px 8px; font-weight: 600; color: #ffffff; font-size: 12px;">{name}</td>
                    <td style="padding: 10px 8px; color: #94a3b8; font-size: 12px;">{city}</td>
                    <td style="padding: 10px 8px; color: #2dd4bf; font-size: 11px; font-family: monospace;">{pkd}</td>
                </tr>
                """
            leads_html = f"""
            <div style="margin: 20px 0; background-color: #0b0f19; border: 1px solid #1e293b; border-radius: 12px; overflow: hidden;">
                <div style="padding: 12px 16px; background-color: #131b2e; font-size: 11px; font-weight: 700; color: #94a3b8; text-transform: uppercase;">
                    Przykładowa próbka leadów z ostatniego tygodnia:
                </div>
                <table width="100%" cellspacing="0" cellpadding="0" border="0" style="padding: 8px;">
                    {rows}
                </table>
            </div>
            """

        body = f"""
        <h2 style="font-size: 18px; font-weight: 700; color: #ffffff; margin-top: 0; margin-bottom: 12px;">
            Poniedziałkowy Raport Rynku CEE 📈
        </h2>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            W ubiegłym tygodniu silnik <strong>DamData</strong> zindeksował łącznie:
        </p>
        <div style="display: inline-block; background-color: #0f2e2b; border: 1px solid #14b8a6; color: #2dd4bf; font-size: 20px; font-weight: 800; padding: 8px 18px; border-radius: 10px; margin-bottom: 16px;">
            +{companies_count:,} nowych firm
        </div>
        <p style="margin-bottom: 16px; line-height: 1.6;">
            Wszystkie podmioty zostały zweryfikowane pod kątem statusu rejestracji w CEIDG i KRS oraz rachunków bankowych na Białej Liście VAT.
        </p>
        {leads_html}
        <p style="color: #94a3b8; font-size: 13px; line-height: 1.6;">
            Chcesz pobrać pełną listę z numerami NIP, REGON, adresami i telefonami do arkusza Excel/CSV lub podpiąć Webhook do swojego CRM?
        </p>
        """

        html_content = self._get_base_template(
            title=f"Raport Nowych Firm: +{companies_count} w minionym tygodniu",
            preheader=f"Podsumowanie rejestracji CEIDG/KRS: +{companies_count} nowych podmiotów.",
            body_html=body,
            cta_text="Przejdź do Bazy Leadów",
            cta_url=f"{frontend_url}/dashboard",
            unsubscribe_url=unsub_url,
        )

        return await self.send_email(
            to=email,
            subject=f"📈 Raport Rynku: +{companies_count:,} nowych firm w minionym tygodniu! (DamData)",
            html_content=html_content,
        )


# Global singleton instance
email_service = EmailClient()
