"""
Webhook Registration, Management, Delivery Logs, and Test Ping Endpoints.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from psycopg import AsyncConnection

from api.database import get_db
from api.dependencies import verify_api_key
from api.schemas.auth import TIER_CONFIG, ApiKeyRecord
from api.schemas.webhook import (
    WebhookCreateRequest,
    WebhookDeliveryResponse,
    WebhookResponse,
    WebhookTestResponse,
)
from api.security import validate_safe_webhook_url
from api.services.user_service import get_or_create_user_api_key
from api.services.webhook_service import (
    delete_webhook,
    list_webhook_deliveries,
    list_webhooks,
    register_webhook,
    test_webhook_delivery,
)

router = APIRouter(prefix="/webhooks", tags=["Webhooks & Live Dispatch"])


@router.post(
    "",
    response_model=WebhookResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a Webhook Endpoint",
    description="Registers an HTTPS callback URL to receive real-time company creation and update events signed with HMAC-SHA256.",
)
async def create_webhook_subscription(
    request: WebhookCreateRequest,
    current_key: ApiKeyRecord = Depends(verify_api_key),
    db: AsyncConnection = Depends(get_db),
) -> WebhookResponse:
    """Registers a new customer webhook endpoint."""
    tier_info = TIER_CONFIG.get(current_key.tier, {})
    if not tier_info.get("has_webhooks", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Real-time Webhook dispatch requires a PRO or ENTERPRISE plan. Please upgrade at https://damdata.pl/pricing.",
        )

    validate_safe_webhook_url(str(request.url))

    if current_key.prefix == "dam_jwt_session":
        user_id = current_key.user_id or current_key.id
        api_key_id = await get_or_create_user_api_key(db, user_id=user_id, tier=current_key.tier)
    else:
        api_key_id = current_key.id
        user_id = current_key.user_id

    return await register_webhook(
        api_key_id=api_key_id,
        request=request,
        db=db,
        user_id=user_id,
    )


@router.get(
    "",
    response_model=list[WebhookResponse],
    summary="List Registered Webhooks",
    description="Returns all active and configured webhook endpoints for the authenticated API key or user session.",
)
async def get_all_webhooks(
    current_key: ApiKeyRecord = Depends(verify_api_key),
    db: AsyncConnection = Depends(get_db),
) -> list[WebhookResponse]:
    """Lists webhooks for caller."""
    if current_key.prefix == "dam_jwt_session":
        user_id = current_key.user_id or current_key.id
        return await list_webhooks(db=db, user_id=user_id)
    return await list_webhooks(db=db, api_key_id=current_key.id)


@router.delete(
    "/{webhook_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a Webhook",
    description="Deactivates and permanently deletes a registered webhook subscription.",
)
async def remove_webhook(
    webhook_id: UUID,
    current_key: ApiKeyRecord = Depends(verify_api_key),
    db: AsyncConnection = Depends(get_db),
):
    """Deletes a webhook."""
    if current_key.prefix == "dam_jwt_session":
        user_id = current_key.user_id or current_key.id
        deleted = await delete_webhook(webhook_id=webhook_id, db=db, user_id=user_id)
    else:
        deleted = await delete_webhook(webhook_id=webhook_id, db=db, api_key_id=current_key.id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Webhook with ID '{webhook_id}' not found.",
        )


@router.get(
    "/{webhook_id}/deliveries",
    response_model=list[WebhookDeliveryResponse],
    summary="List Webhook Delivery History",
    description="Returns the execution and delivery logs, response status codes, and error messages for a webhook.",
)
async def get_webhook_deliveries(
    webhook_id: UUID,
    limit: int = Query(default=50, ge=1, le=100, description="Max delivery records to return"),
    current_key: ApiKeyRecord = Depends(verify_api_key),
    db: AsyncConnection = Depends(get_db),
) -> list[WebhookDeliveryResponse]:
    """Retrieves delivery logs for a specific webhook."""
    if current_key.prefix == "dam_jwt_session":
        user_id = current_key.user_id or current_key.id
        return await list_webhook_deliveries(
            webhook_id=webhook_id,
            db=db,
            user_id=user_id,
            limit=limit,
        )
    return await list_webhook_deliveries(
        webhook_id=webhook_id,
        db=db,
        api_key_id=current_key.id,
        limit=limit,
    )


@router.post(
    "/{webhook_id}/test",
    response_model=WebhookTestResponse,
    summary="Trigger Test Ping to Webhook",
    description="Dispatches a mock 'company.test' event to the configured webhook URL to verify payload reception and signature validation.",
)
async def test_webhook(
    webhook_id: UUID,
    current_key: ApiKeyRecord = Depends(verify_api_key),
    db: AsyncConnection = Depends(get_db),
) -> WebhookTestResponse:
    """Dispatches a test event ping to target webhook URL."""
    if current_key.prefix == "dam_jwt_session":
        user_id = current_key.user_id or current_key.id
        return await test_webhook_delivery(
            webhook_id=webhook_id,
            db=db,
            user_id=user_id,
        )
    return await test_webhook_delivery(
        webhook_id=webhook_id,
        db=db,
        api_key_id=current_key.id,
    )
