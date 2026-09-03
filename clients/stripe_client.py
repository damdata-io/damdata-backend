"""
Stripe Client for Subscriptions, Dynamic Checkouts (BLIK, Cards, P24), Customer Portal, and Webhooks.
"""

import logging
from typing import Any

import stripe

from api.config import get_settings

logger = logging.getLogger(__name__)


class StripeClient:
    """Client for Stripe Subscriptions, Checkout, Billing Portal, and Webhooks."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self.secret_key = self.settings.STRIPE_SECRET_KEY
        self.publishable_key = self.settings.STRIPE_PUBLISHABLE_KEY
        self.webhook_secret = self.settings.STRIPE_WEBHOOK_SECRET

        if self.secret_key:
            stripe.api_key = self.secret_key

    @property
    def is_configured(self) -> bool:
        """Returns True if Stripe live/test secret key is provided."""
        return bool(self.secret_key and len(self.secret_key) > 5)

    def get_price_id_or_data(self, plan: str, interval: str = "monthly") -> dict[str, Any]:
        """
        Maps plan tier to either configured Stripe Price ID or inline price data in PLN.
        """
        plan_upper = plan.upper()
        interval_lower = "year" if interval.lower() == "yearly" else "month"

        # Check configured price IDs first
        if plan_upper == "PRO":
            if interval_lower == "year" and self.settings.STRIPE_PRO_YEARLY_PRICE_ID:
                return {"price": self.settings.STRIPE_PRO_YEARLY_PRICE_ID}
            if self.settings.STRIPE_PRO_MONTHLY_PRICE_ID:
                return {"price": self.settings.STRIPE_PRO_MONTHLY_PRICE_ID}
            # Inline price fallback (PLN)
            unit_amount = 478800 if interval_lower == "year" else 49900  # 399/mo yearly or 499/mo in grosze
            return {
                "price_data": {
                    "currency": "pln",
                    "product_data": {
                        "name": f"DamData PRO ({'Roczny' if interval_lower == 'year' else 'Miesięczny'})",
                        "description": "Pełny dostęp do 50k firm, 120 req/min API, 5 Webhooków, eksport CSV",
                    },
                    "unit_amount": unit_amount,
                    "recurring": {"interval": interval_lower},
                }
            }

        if plan_upper == "ENTERPRISE":
            if interval_lower == "year" and self.settings.STRIPE_ENTERPRISE_YEARLY_PRICE_ID:
                return {"price": self.settings.STRIPE_ENTERPRISE_YEARLY_PRICE_ID}
            if self.settings.STRIPE_ENTERPRISE_MONTHLY_PRICE_ID:
                return {"price": self.settings.STRIPE_ENTERPRISE_MONTHLY_PRICE_ID}
            unit_amount = 1078800 if interval_lower == "year" else 109900  # 899/mo yearly or 1099/mo in grosze
            return {
                "price_data": {
                    "currency": "pln",
                    "product_data": {
                        "name": f"DamData ENTERPRISE ({'Roczny' if interval_lower == 'year' else 'Miesięczny'})",
                        "description": "Dedykowana infrastruktura, 600 req/min API, nielimitowane leady i webhooki",
                    },
                    "unit_amount": unit_amount,
                    "recurring": {"interval": interval_lower},
                }
            }

        # Basic Plan
        if interval_lower == "year" and self.settings.STRIPE_BASIC_YEARLY_PRICE_ID:
            return {"price": self.settings.STRIPE_BASIC_YEARLY_PRICE_ID}
        if self.settings.STRIPE_BASIC_MONTHLY_PRICE_ID:
            return {"price": self.settings.STRIPE_BASIC_MONTHLY_PRICE_ID}

        unit_amount = 178800 if interval_lower == "year" else 17900
        return {
            "price_data": {
                "currency": "pln",
                "product_data": {
                    "name": f"DamData BASIC ({'Roczny' if interval_lower == 'year' else 'Miesięczny'})",
                    "description": "Dostęp do panelu i przeglądarki leadów, ręczny eksport CSV",
                },
                "unit_amount": unit_amount,
                "recurring": {"interval": interval_lower},
            }
        }

    async def create_checkout_session(
        self,
        user_id: str,
        email: str,
        name: str,
        plan: str = "PRO",
        interval: str = "monthly",
        customer_id: str | None = None,
        locale: str = "pl",
    ) -> str:
        """
        Creates a Stripe Checkout session with BLIK, Card, Przelewy24, and Apple/Google Pay.
        """
        redirect_url = f"{self.settings.FRONTEND_URL}/dashboard/billing?success=true&plan={plan.lower()}"

        if not self.is_configured:
            logger.info("ℹ️ [Stripe] Using Sandbox Simulation checkout for user %s (%s)", user_id, plan)
            return (
                f"{self.settings.FRONTEND_URL}/dashboard/billing?sandbox=true&user_id={user_id}"
                f"&plan={plan.upper()}&interval={interval}"
            )

        stripe.api_key = self.secret_key

        price_item = self.get_price_id_or_data(plan, interval)
        line_items = [{"quantity": 1, **price_item}]

        # Ensure valid Stripe locale (e.g. 'pl', 'en', 'auto')
        stripe_locale = "pl" if locale == "pl" else ("en" if locale == "en" else "auto")

        session_params: dict[str, Any] = {
            "mode": "subscription",
            "locale": stripe_locale,
            "line_items": line_items,
            "success_url": f"{self.settings.FRONTEND_URL}/dashboard/billing?success=true&session_id={{CHECKOUT_SESSION_ID}}",
            "cancel_url": f"{self.settings.FRONTEND_URL}/dashboard/billing?canceled=true",
            "client_reference_id": str(user_id),
            "metadata": {
                "user_id": str(user_id),
                "plan": plan.upper(),
                "interval": interval.lower(),
            },
            "subscription_data": {
                "metadata": {
                    "user_id": str(user_id),
                    "plan": plan.upper(),
                }
            },
            "allow_promotion_codes": True,
            "billing_address_collection": "auto",
            "tax_id_collection": {"enabled": True},  # Collects NIP / EU VAT for reverse charge and invoice compliance!
            "automatic_tax": {"enabled": True},  # Automatic tax calculation (VAT, Reverse Charge)
        }

        if customer_id:
            session_params["customer"] = customer_id
            session_params["customer_update"] = {"name": "auto", "address": "auto"}
        else:
            session_params["customer_email"] = email

        try:
            session = stripe.checkout.Session.create(**session_params)
            return session.url or redirect_url
        except Exception as e:
            logger.error("❌ [Stripe Checkout] Failed to create session: %s", e)
            return redirect_url

    async def create_customer_portal_session(self, customer_id: str | None) -> str:
        """Creates a Stripe Billing Customer Portal session for invoices and payment method management."""
        return_url = f"{self.settings.FRONTEND_URL}/dashboard/billing"

        if not self.is_configured or not customer_id:
            return return_url

        stripe.api_key = self.secret_key
        try:
            portal_session = stripe.billing_portal.Session.create(
                customer=customer_id,
                return_url=return_url,
            )
            return portal_session.url
        except Exception as e:
            logger.error("❌ [Stripe Portal] Failed to create portal session: %s", e)
            return return_url

    def construct_webhook_event(self, payload_bytes: bytes, sig_header: str | None) -> stripe.Event | dict[str, Any]:
        """
        Cryptographically validates and constructs Stripe webhook event.
        """
        if not self.webhook_secret or not self.is_configured:
            # In test mode without secret configured, decode JSON payload safely
            import json

            return json.loads(payload_bytes.decode("utf-8"))

        if not sig_header:
            raise ValueError("Missing Stripe-Signature header")

        return stripe.Webhook.construct_event(
            payload=payload_bytes,
            sig_header=sig_header,
            secret=self.webhook_secret,
        )


stripe_client = StripeClient()
