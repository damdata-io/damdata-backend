"""
Webhook Management, HMAC-SHA256 Signing, and Asynchronous Dispatcher Service.
"""

import hashlib
import hmac
import json
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

if TYPE_CHECKING:
    from models.common import ParsedCompanyPayload

import httpx
from psycopg import AsyncConnection

from api.schemas.webhook import (
    WebhookCreateRequest,
    WebhookDeliveryResponse,
    WebhookResponse,
    WebhookTestResponse,
)
from api.security import check_safe_webhook_url, validate_safe_webhook_url


def generate_webhook_secret() -> str:
    """Generates a secure, random webhook signing secret."""
    return f"whsec_{secrets.token_hex(24)}"


def compute_webhook_signature(payload_str: str, secret: str, timestamp: int | None = None) -> tuple[str, int]:
    """
    Computes standard HMAC-SHA256 signature header matching Stripe/GitHub webhook standards.
    Format: t=<timestamp>,v1=<signature_hex>
    """
    ts = timestamp if timestamp is not None else int(time.time())
    signed_payload = f"{ts}.{payload_str}"
    signature = hmac.new(
        secret.encode("utf-8"),
        signed_payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    header_val = f"t={ts},v1={signature}"
    return header_val, ts


def generate_signature(payload: str | bytes | dict[str, Any], secret: str, timestamp: int | None = None) -> str:
    """
    Computes standard HMAC-SHA256 signature header matching Stripe/GitHub webhook standards.
    Format: t=<timestamp>,v1=<signature_hex>
    """
    if isinstance(payload, bytes):
        payload_str = payload.decode("utf-8")
    elif isinstance(payload, dict):
        payload_str = json.dumps(payload, default=str, ensure_ascii=False)
    else:
        payload_str = str(payload)
    header_val, _ = compute_webhook_signature(payload_str, secret, timestamp)
    return header_val


async def register_webhook(
    api_key_id: UUID,
    request: WebhookCreateRequest,
    db: AsyncConnection,
    user_id: UUID | None = None,
) -> WebhookResponse:
    """Registers a new customer webhook in PostgreSQL after SSRF validation."""
    validated_url = validate_safe_webhook_url(str(request.url))
    secret = generate_webhook_secret()
    webhook_id = uuid4()
    now = datetime.now(UTC)

    async with db.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO webhooks (id, api_key_id, user_id, name, url, secret, events, filter_pkd, filter_voivodeship, is_active)
            VALUES (%(id)s, %(api_key_id)s, %(user_id)s, %(name)s, %(url)s, %(secret)s, %(events)s, %(filter_pkd)s, %(filter_voivodeship)s, TRUE)
            RETURNING created_at, updated_at;
            """,
            {
                "id": webhook_id,
                "api_key_id": api_key_id,
                "user_id": user_id,
                "name": request.name,
                "url": validated_url,
                "secret": secret,
                "events": request.events,
                "filter_pkd": request.filter_pkd,
                "filter_voivodeship": request.filter_voivodeship.upper() if request.filter_voivodeship else None,
            },
        )
        row = await cur.fetchone()
        await db.commit()

    return WebhookResponse(
        id=webhook_id,
        name=request.name,
        url=validated_url,
        secret=secret,
        events=request.events,
        filter_pkd=request.filter_pkd,
        filter_voivodeship=request.filter_voivodeship,
        is_active=True,
        api_key_id=api_key_id,
        user_id=user_id,
        created_at=row[0] if row else now,
        updated_at=row[1] if row else now,
    )


async def list_webhooks(
    db: AsyncConnection,
    api_key_id: UUID | None = None,
    user_id: UUID | None = None,
) -> list[WebhookResponse]:
    """Lists all active and registered webhooks for the calling API key or user session."""
    async with db.cursor() as cur:
        if user_id:
            await cur.execute(
                """
                SELECT id, name, url, secret, events, filter_pkd, filter_voivodeship, is_active, created_at, updated_at, api_key_id, user_id
                FROM webhooks
                WHERE user_id = %(user_id)s
                   OR api_key_id IN (SELECT id FROM api_keys WHERE user_id = %(user_id)s)
                ORDER BY created_at DESC;
                """,
                {"user_id": user_id},
            )
        else:
            await cur.execute(
                """
                SELECT id, name, url, secret, events, filter_pkd, filter_voivodeship, is_active, created_at, updated_at, api_key_id, user_id
                FROM webhooks
                WHERE api_key_id = %(api_key_id)s
                ORDER BY created_at DESC;
                """,
                {"api_key_id": api_key_id},
            )
        rows = await cur.fetchall()

    return [
        WebhookResponse(
            id=r[0],
            name=r[1],
            url=r[2],
            secret=r[3],
            events=r[4] or ["company.created"],
            filter_pkd=r[5],
            filter_voivodeship=r[6],
            is_active=r[7],
            created_at=r[8],
            updated_at=r[9],
            api_key_id=r[10] if len(r) > 10 else None,
            user_id=r[11] if len(r) > 11 else None,
        )
        for r in rows
    ]


async def delete_webhook(
    webhook_id: UUID,
    db: AsyncConnection,
    api_key_id: UUID | None = None,
    user_id: UUID | None = None,
) -> bool:
    """Deletes/deactivates a webhook belonging to the authenticated client or user."""
    async with db.cursor() as cur:
        if user_id:
            await cur.execute(
                """
                DELETE FROM webhooks
                WHERE id = %(id)s
                  AND (user_id = %(user_id)s OR api_key_id IN (SELECT id FROM api_keys WHERE user_id = %(user_id)s))
                RETURNING id;
                """,
                {"id": webhook_id, "user_id": user_id},
            )
        else:
            await cur.execute(
                """
                DELETE FROM webhooks
                WHERE id = %(id)s AND api_key_id = %(api_key_id)s
                RETURNING id;
                """,
                {"id": webhook_id, "api_key_id": api_key_id},
            )
        row = await cur.fetchone()
        await db.commit()

    return bool(row)


async def list_webhook_deliveries(
    webhook_id: UUID,
    db: AsyncConnection,
    api_key_id: UUID | None = None,
    user_id: UUID | None = None,
    limit: int = 50,
) -> list[WebhookDeliveryResponse]:
    """Retrieves delivery attempt history and status codes for a given webhook."""
    async with db.cursor() as cur:
        # Verify ownership
        if user_id:
            await cur.execute(
                """
                SELECT 1 FROM webhooks
                WHERE id = %(id)s
                  AND (user_id = %(user_id)s OR api_key_id IN (SELECT id FROM api_keys WHERE user_id = %(user_id)s));
                """,
                {"id": webhook_id, "user_id": user_id},
            )
        else:
            await cur.execute(
                "SELECT 1 FROM webhooks WHERE id = %(id)s AND api_key_id = %(api_key_id)s;",
                {"id": webhook_id, "api_key_id": api_key_id},
            )
        if not await cur.fetchone():
            return []

        await cur.execute(
            """
            SELECT id, webhook_id, event_type, status, status_code, attempts, max_attempts,
                   error_message, created_at, delivered_at
            FROM webhook_deliveries
            WHERE webhook_id = %(webhook_id)s
            ORDER BY created_at DESC
            LIMIT %(limit)s;
            """,
            {"webhook_id": webhook_id, "limit": limit},
        )
        rows = await cur.fetchall()

    return [
        WebhookDeliveryResponse(
            id=r[0],
            webhook_id=r[1],
            event_type=r[2],
            status=r[3],
            status_code=r[4],
            attempts=r[5],
            max_attempts=r[6],
            error_message=r[7],
            created_at=r[8],
            delivered_at=r[9],
        )
        for r in rows
    ]


async def send_webhook_http(
    url: str,
    secret: str,
    event_type: str,
    payload: dict[str, Any],
) -> tuple[bool, int | None, str | None, float]:
    """
    Sends an HTTP POST webhook request with HMAC-SHA256 signature headers.
    Returns: (is_success, status_code, response_body_snippet, latency_ms)
    """
    # Verify SSRF safety before dispatching
    is_safe, ssrf_error = check_safe_webhook_url(url)
    if not is_safe:
        return False, None, f"Blocked by SSRF protection: {ssrf_error}", 0.0

    payload_str = json.dumps(payload, default=str, ensure_ascii=False)
    signature_header, _ = compute_webhook_signature(payload_str, secret)

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "DamData-Webhook-Dispatcher/1.0",
        "X-DamData-Event": event_type,
        "X-DamData-Signature": signature_header,
    }

    start_time = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            resp = await client.post(url, content=payload_str, headers=headers)
            latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
            is_success = 200 <= resp.status_code < 300
            body_snippet = resp.text[:500] if resp.text else None
            return is_success, resp.status_code, body_snippet, latency_ms
    except httpx.RequestError as e:
        latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
        return False, None, f"Network/Connection error: {e}", latency_ms
    except Exception as e:
        latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
        return False, None, f"Unexpected delivery error: {e}", latency_ms


async def test_webhook_delivery(
    webhook_id: UUID,
    db: AsyncConnection,
    api_key_id: UUID | None = None,
    user_id: UUID | None = None,
) -> WebhookTestResponse:
    """Executes a real test ping to a customer-configured webhook URL."""
    async with db.cursor() as cur:
        if user_id:
            await cur.execute(
                """
                SELECT url, secret FROM webhooks
                WHERE id = %(id)s
                  AND (user_id = %(user_id)s OR api_key_id IN (SELECT id FROM api_keys WHERE user_id = %(user_id)s));
                """,
                {"id": webhook_id, "user_id": user_id},
            )
        else:
            await cur.execute(
                "SELECT url, secret FROM webhooks WHERE id = %(id)s AND api_key_id = %(api_key_id)s;",
                {"id": webhook_id, "api_key_id": api_key_id},
            )
        row = await cur.fetchone()

    if not row:
        return WebhookTestResponse(
            success=False,
            status_code=None,
            response_time_ms=0.0,
            message="Webhook not found or does not belong to your account.",
        )

    url, secret = row
    validate_safe_webhook_url(url)
    test_payload = {
        "event": "company.test",
        "timestamp": datetime.now(UTC).isoformat(),
        "data": {
            "message": "DamData Webhook Dispatcher connection test successful!",
            "sample_company": {
                "tax_id": "5260250995",
                "name": "TEST COMPANY SP. Z O.O.",
                "legal_form": "LLC",
                "status": "ACTIVE",
                "main_pkd": "62.01.Z",
                "voivodeship": "MAZOWIECKIE",
                "is_vat_active": True,
            },
        },
    }

    success, code, body, latency = await send_webhook_http(url, secret, "company.test", test_payload)

    msg = f"Webhook test returned HTTP {code} in {latency}ms." if code else f"Webhook test failed: {body}"
    return WebhookTestResponse(
        success=success,
        status_code=code,
        response_time_ms=latency,
        message=msg,
    )


def build_company_event_payload(
    company_id: str,
    payload: "ParsedCompanyPayload",
) -> dict[str, Any]:
    """Formats normalized pipeline entity into webhook-ready event payload."""
    c = payload.company
    main_addr = next((a for a in payload.addresses if a.address_type == "MAIN"), None)
    if not main_addr and payload.addresses:
        main_addr = payload.addresses[0]

    pkd_codes = [ind.code for ind in payload.industries]
    main_pkd = next((ind.code for ind in payload.industries if ind.is_main), None) or (
        pkd_codes[0] if pkd_codes else None
    )

    return {
        "id": str(company_id),
        "tax_id": c.tax_id,
        "vat_id": c.vat_id,
        "reg_id": c.reg_id,
        "court_id": c.court_id,
        "name": c.name,
        "short_name": c.short_name,
        "legal_form": c.legal_form,
        "status": c.status,
        "country_code": c.country_code,
        "registration_date": str(c.registration_date) if c.registration_date else None,
        "start_date": str(c.start_date) if c.start_date else None,
        "main_pkd": main_pkd,
        "pkd_codes": pkd_codes,
        "main_address": (
            {
                "street": main_addr.street,
                "building_no": main_addr.building_no,
                "apartment_no": main_addr.apartment_no,
                "city": main_addr.city,
                "postal_code": main_addr.postal_code,
                "voivodeship": main_addr.voivodeship,
                "country_code": main_addr.country_code or "PL",
            }
            if main_addr
            else None
        ),
    }


async def dispatch_company_events_batch(
    event_type: str,
    company_payloads: list[dict[str, Any]],
    db: AsyncConnection,
) -> int:
    """
    Finds all active webhooks matching the event and filters, logs delivery records,
    and dispatches notifications asynchronously with exponential backoff handling.
    Fetches active webhooks once per batch to avoid unnecessary DB queries.
    Returns the total number of deliveries dispatched.
    """
    if not company_payloads:
        return 0

    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT id, url, secret, events, filter_pkd, filter_voivodeship
            FROM webhooks
            WHERE is_active = TRUE;
            """
        )
        webhooks = await cur.fetchall()

    if not webhooks:
        return 0

    deliveries_count = 0

    for company_payload in company_payloads:
        company_voivodeship = (company_payload.get("main_address") or {}).get("voivodeship")
        company_pkds = company_payload.get("pkd_codes") or []

        for wh in webhooks:
            wh_id, url, secret, events, filter_pkd, filter_voiv = wh

            # 1. Event subscription check
            if event_type not in (events or []):
                continue

            # 2. Voivodeship filter check
            if filter_voiv and company_voivodeship and filter_voiv.upper() != company_voivodeship.upper():
                continue

            # 3. PKD filter check
            if filter_pkd:
                matching_pkd = set(filter_pkd).intersection(set(company_pkds))
                if not matching_pkd:
                    continue

            # 4. Record initial delivery in PostgreSQL
            delivery_id = uuid4()
            full_event_payload = {
                "event": event_type,
                "event_id": str(delivery_id),
                "timestamp": datetime.now(UTC).isoformat(),
                "data": company_payload,
            }

            success, code, body, _ = await send_webhook_http(url, secret, event_type, full_event_payload)

            status_str = "SUCCESS" if success else "FAILED"
            now = datetime.now(UTC)
            next_retry = now + timedelta(minutes=1) if not success else None

            async with db.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO webhook_deliveries (
                        id, webhook_id, event_type, payload, status, status_code,
                        response_body, attempts, max_attempts, next_retry_at,
                        error_message, delivered_at
                    )
                    VALUES (
                        %(id)s, %(webhook_id)s, %(event_type)s, %(payload)s, %(status)s, %(status_code)s,
                        %(response_body)s, 1, 3, %(next_retry_at)s, %(error_message)s, %(delivered_at)s
                    );
                    """,
                    {
                        "id": delivery_id,
                        "webhook_id": wh_id,
                        "event_type": event_type,
                        "payload": json.dumps(full_event_payload, default=str),
                        "status": status_str,
                        "status_code": code,
                        "response_body": body[:500] if body else None,
                        "next_retry_at": next_retry,
                        "error_message": body if not success else None,
                        "delivered_at": now if success else None,
                    },
                )
                await db.commit()

            deliveries_count += 1

    return deliveries_count


async def dispatch_company_event(
    event_type: str,
    company_payload: dict[str, Any],
    db: AsyncConnection,
) -> int:
    """
    Finds all active webhooks matching the event and filters, logs delivery records,
    and dispatches notifications asynchronously with exponential backoff handling.
    """
    return await dispatch_company_events_batch(event_type, [company_payload], db)


def dispatch_company_events_sync(
    conn_str: str,
    event_type: str,
    company_payloads: list[dict[str, Any]],
) -> int:
    """
    Synchronous bridge for background ETL pipelines to dispatch webhook events.
    Creates an ephemeral async connection and runs dispatch_company_events_batch.
    Ensures pipeline never crashes if webhook dispatch or network fails.
    """
    if not company_payloads:
        return 0

    import asyncio
    import concurrent.futures

    import psycopg

    async def _runner() -> int:
        async with await psycopg.AsyncConnection.connect(conn_str) as async_conn:
            return await dispatch_company_events_batch(event_type, company_payloads, async_conn)

    try:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(lambda: asyncio.run(_runner()))
                return future.result()
        else:
            return asyncio.run(_runner())
    except Exception as exc:
        print(f"⚠️ [Webhook Dispatcher] Failed to dispatch {len(company_payloads)} {event_type} events: {exc}")
        return 0


async def retry_failed_webhooks(
    db: AsyncConnection,
    batch_size: int = 50,
) -> tuple[int, int]:
    """
    Finds failed webhook deliveries where attempts < max_attempts and next_retry_at <= NOW(),
    re-attempts delivery, and updates delivery records with exponential backoff or terminal failure.
    Returns: (successful_retries, failed_retries)
    """
    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT d.id, d.webhook_id, d.event_type, d.payload, d.attempts, d.max_attempts,
                   w.url, w.secret, w.is_active
            FROM webhook_deliveries d
            JOIN webhooks w ON w.id = d.webhook_id
            WHERE d.status IN ('FAILED', 'PENDING')
              AND d.attempts < d.max_attempts
              AND d.next_retry_at IS NOT NULL
              AND d.next_retry_at <= CURRENT_TIMESTAMP
            ORDER BY d.next_retry_at ASC
            LIMIT %(limit)s;
            """,
            {"limit": batch_size},
        )
        retry_candidates = await cur.fetchall()

    if not retry_candidates:
        return 0, 0

    succeeded = 0
    failed = 0

    for row in retry_candidates:
        d_id, wh_id, event_type, payload_raw, attempts, max_attempts, url, secret, is_active = row

        if not is_active:
            async with db.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE webhook_deliveries
                    SET status = 'FAILED',
                        error_message = 'Webhook deactivated by owner',
                        next_retry_at = NULL
                    WHERE id = %(id)s;
                    """,
                    {"id": d_id},
                )
                await db.commit()
            failed += 1
            continue

        payload_dict = json.loads(payload_raw) if isinstance(payload_raw, str) else payload_raw
        if not isinstance(payload_dict, dict):
            payload_dict = {"event": event_type, "data": payload_raw}

        new_attempts = attempts + 1
        success, code, body, _ = await send_webhook_http(url, secret, event_type, payload_dict)

        now_dt = datetime.now(UTC)
        if success:
            async with db.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE webhook_deliveries
                    SET status = 'SUCCESS',
                        status_code = %(code)s,
                        response_body = %(body)s,
                        attempts = %(attempts)s,
                        error_message = NULL,
                        next_retry_at = NULL,
                        delivered_at = %(delivered_at)s
                    WHERE id = %(id)s;
                    """,
                    {
                        "id": d_id,
                        "code": code,
                        "body": body[:500] if body else None,
                        "attempts": new_attempts,
                        "delivered_at": now_dt,
                    },
                )
                await db.commit()
            succeeded += 1
        else:
            is_terminal = new_attempts >= max_attempts
            backoff_minutes = 2 ** (new_attempts - 1)
            next_retry = None if is_terminal else now_dt + timedelta(minutes=backoff_minutes)
            err_msg = (
                f"Exhausted {max_attempts} attempts. Last error: {body}"
                if is_terminal
                else (body or f"HTTP {code} delivery failed")
            )

            async with db.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE webhook_deliveries
                    SET status = 'FAILED',
                        status_code = %(code)s,
                        response_body = %(body)s,
                        attempts = %(attempts)s,
                        error_message = %(error_msg)s,
                        next_retry_at = %(next_retry)s
                    WHERE id = %(id)s;
                    """,
                    {
                        "id": d_id,
                        "code": code,
                        "body": body[:500] if body else None,
                        "attempts": new_attempts,
                        "error_msg": err_msg[:500] if err_msg else None,
                        "next_retry": next_retry,
                    },
                )
                await db.commit()
            failed += 1

    return succeeded, failed


def retry_failed_webhooks_sync(
    conn_str: str,
    batch_size: int = 50,
) -> tuple[int, int]:
    """Synchronous runner for background scheduler to retry failed webhooks."""
    import asyncio
    import concurrent.futures

    import psycopg

    async def _runner() -> tuple[int, int]:
        async with await psycopg.AsyncConnection.connect(conn_str) as async_conn:
            return await retry_failed_webhooks(async_conn, batch_size=batch_size)

    try:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(lambda: asyncio.run(_runner()))
                return future.result()
        else:
            return asyncio.run(_runner())
    except Exception as exc:
        print(f"⚠️ [Webhook Retry] Error retrying failed webhooks: {exc}")
        return 0, 0
