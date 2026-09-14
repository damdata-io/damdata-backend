"""
Newsletter Subscription & 1-Click Unsubscribe Endpoints.
Compliant with GDPR / RODO and e-Privacy directives.
"""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from api.database import get_db
from api.security import decode_access_token
from clients.email_client import email_service

router = APIRouter(prefix="/newsletter", tags=["Newsletter & Unsubscribe"])


class NewsletterSubscribeRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255, description="Subscriber email address")
    source: str = Field(
        default="LANDING_PAGE", description="Acquisition channel (e.g. LANDING_PAGE, WAITLIST_CZ, COVERAGE_SECTION)"
    )


class NewsletterUnsubscribeRequest(BaseModel):
    token: str = Field(..., description="Cryptographic unsubscribe token")


class NewsletterResponse(BaseModel):
    message: str
    email: str | None = None


@router.post(
    "/subscribe",
    response_model=NewsletterResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Subscribe to Weekly CEE Market Digest",
    description="Adds email to weekly company intelligence digest and dispatches welcome sample.",
)
async def subscribe_newsletter(
    payload: NewsletterSubscribeRequest,
    background_tasks: BackgroundTasks,
    db=Depends(get_db),
) -> NewsletterResponse:
    """Subscribes an email to the weekly market digest and registers in database."""
    email_clean = str(payload.email).strip().lower()

    async with db.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO newsletter_subscribers (email, source, is_active, unsubscribed_at)
            VALUES (%(email)s, %(source)s, TRUE, NULL)
            ON CONFLICT (email) DO UPDATE
            SET is_active = TRUE, unsubscribed_at = NULL, updated_at = CURRENT_TIMESTAMP
            RETURNING id;
            """,
            {"email": email_clean, "source": payload.source},
        )
        await cur.execute(
            """
            UPDATE users
            SET marketing_opt_in = TRUE, unsubscribed_at = NULL, updated_at = CURRENT_TIMESTAMP
            WHERE email = %(email)s;
            """,
            {"email": email_clean},
        )
        await db.commit()

    # Dispatch welcome email with sample leads asynchronously
    if payload.source.startswith("WAITLIST_"):
        background_tasks.add_task(
            email_service.send_waitlist_early_access_email,
            email=email_clean,
            source=payload.source,
        )
        msg = "Dziękujemy! Twój kod rabatowy 30% na 1. miesiąc oraz potwierdzenie Early Access zostały wysłane na Twój adres e-mail."
    else:
        background_tasks.add_task(
            email_service.send_newsletter_welcome_email,
            email=email_clean,
        )
        msg = "Dziękujemy! Zostałeś pomyślnie zapisany do cotygodniowego Raportu Nowych Firm DamData."

    return NewsletterResponse(
        message=msg,
        email=email_clean,
    )


@router.get(
    "/unsubscribe",
    response_model=NewsletterResponse,
    summary="1-Click Unsubscribe from Newsletter (GET)",
    description="Validates cryptographic token and unsets marketing opt-in for user and subscriber records.",
)
async def unsubscribe_newsletter_get(
    token: str = Query(..., description="Unsubscribe token from email footer"),
    db=Depends(get_db),
) -> NewsletterResponse:
    """1-click unsubscribe via GET link."""
    return await _process_unsubscribe(token, db)


@router.post(
    "/unsubscribe",
    response_model=NewsletterResponse,
    summary="1-Click Unsubscribe from Newsletter (POST)",
    description="Validates cryptographic token and unsets marketing opt-in for user and subscriber records.",
)
async def unsubscribe_newsletter_post(
    payload: NewsletterUnsubscribeRequest,
    db=Depends(get_db),
) -> NewsletterResponse:
    """1-click unsubscribe via POST payload."""
    return await _process_unsubscribe(payload.token, db)


async def _process_unsubscribe(token: str, db) -> NewsletterResponse:
    """Internal helper to decode token and update database flags."""
    token_data = decode_access_token(token)
    if not token_data or token_data.get("type") != "unsubscribe" or not token_data.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nieprawidłowy lub wygasły link wypisania z newslettera.",
        )

    email = str(token_data["sub"]).strip().lower()

    async with db.cursor() as cur:
        # 1. Update newsletter_subscribers
        await cur.execute(
            """
            UPDATE newsletter_subscribers
            SET is_active = FALSE, unsubscribed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
            WHERE email = %(email)s;
            """,
            {"email": email},
        )

        # 2. Update users marketing preferences
        await cur.execute(
            """
            UPDATE users
            SET marketing_opt_in = FALSE, unsubscribed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
            WHERE email = %(email)s;
            """,
            {"email": email},
        )
        await db.commit()

    return NewsletterResponse(
        message="Twój adres e-mail został pomyślnie wypisany z wiadomości marketingowych i cotygodniowych raportów DamData.",
        email=email,
    )
