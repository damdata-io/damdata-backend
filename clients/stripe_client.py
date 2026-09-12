"""
Stripe Client for Subscriptions, Checkouts (Cards, Apple Pay, Google Pay), Customer Portal, and Webhooks.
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

    def get_price_id(self, plan: str, interval: str = "monthly") -> dict[str, Any]:
        """
        Maps plan tier and billing interval directly to configured Stripe Price ID.
        Throws ValueError if the required Stripe Price ID is not configured in environment.
        """
        plan_upper = plan.upper()
        interval_lower = "year" if interval.lower() == "yearly" else "month"

        if plan_upper == "PRO":
            price_id = (
                self.settings.STRIPE_PRO_YEARLY_PRICE_ID
                if interval_lower == "year"
                else self.settings.STRIPE_PRO_MONTHLY_PRICE_ID
            )
            if not price_id:
                raise ValueError(
                    f"Stripe Price ID for PRO ({interval_lower}) is not configured. "
                    "Please set STRIPE_PRO_MONTHLY_PRICE_ID / STRIPE_PRO_YEARLY_PRICE_ID in .env."
                )
            return {"price": price_id}

        if plan_upper == "BASIC":
            price_id = (
                self.settings.STRIPE_BASIC_YEARLY_PRICE_ID
                if interval_lower == "year"
                else self.settings.STRIPE_BASIC_MONTHLY_PRICE_ID
            )
            if not price_id:
                raise ValueError(
                    f"Stripe Price ID for BASIC ({interval_lower}) is not configured. "
                    "Please set STRIPE_BASIC_MONTHLY_PRICE_ID / STRIPE_BASIC_YEARLY_PRICE_ID in .env."
                )
            return {"price": price_id}

        raise ValueError(f"Plan {plan} does not have a self-service Stripe price.")

    async def create_checkout_session(
        self,
        user_id: str,
        email: str,
        name: str,
        plan: str = "PRO",
        interval: str = "monthly",
        customer_id: str | None = None,
        locale: str = "pl",
        frontend_url: str | None = None,
    ) -> str:
        """
        Creates a Stripe Checkout session with Cards, Apple Pay, and Google Pay.
        """
        base_url = (frontend_url or self.settings.FRONTEND_URL).rstrip("/")
        redirect_url = f"{base_url}/dashboard/billing?success=true&plan={plan.lower()}"

        if not self.is_configured:
            logger.info("ℹ️ [Stripe] Using Sandbox Simulation checkout for user %s (%s)", user_id, plan)
            return (
                f"{base_url}/dashboard/billing?sandbox=true&user_id={user_id}&plan={plan.upper()}&interval={interval}"
            )

        stripe.api_key = self.secret_key

        price_item = self.get_price_id(plan, interval)
        line_items = [{"quantity": 1, **price_item}]

        # Ensure valid Stripe locale (e.g. 'pl', 'en', 'auto')
        stripe_locale = "pl" if locale == "pl" else ("en" if locale == "en" else "auto")

        session_params: dict[str, Any] = {
            "mode": "subscription",
            "locale": stripe_locale,
            "line_items": line_items,
            "success_url": f"{base_url}/dashboard/billing?success=true&session_id={{CHECKOUT_SESSION_ID}}",
            "cancel_url": f"{base_url}/dashboard/billing?canceled=true",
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

    async def create_customer_portal_session(self, customer_id: str | None, return_url: str | None = None) -> str:
        """Creates a Stripe Billing Customer Portal session for invoices and payment method management."""
        target_return_url = (return_url or f"{self.settings.FRONTEND_URL}/dashboard/billing").rstrip("/")

        if not self.is_configured or not customer_id:
            return target_return_url

        stripe.api_key = self.secret_key
        try:
            portal_session = stripe.billing_portal.Session.create(
                customer=customer_id,
                return_url=target_return_url,
            )
            return portal_session.url
        except Exception as e:
            logger.error("❌ [Stripe Portal] Failed to create portal session: %s", e)
            return target_return_url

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
