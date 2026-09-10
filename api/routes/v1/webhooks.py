"""
Webhook Registration, Management, Delivery Logs, and Test Ping Endpoints.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from psycopg import AsyncConnection

from api.database import get_db
from api.dependencies import verify_api_key
from api.schemas.auth import ApiKeyRecord
from api.schemas.webhook import (
    WebhookCreateRequest,
    WebhookDeliveryResponse,
    WebhookResponse,
    WebhookTestResponse,
)
from api.security import validate_safe_webhook_url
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
    validate_safe_webhook_url(str(request.url))
    return await register_webhook(
        api_key_id=current_key.id,
        request=request,
        db=db,
    )


@router.get(
    "",
    response_model=list[WebhookResponse],
    summary="List Registered Webhooks",
    description="Returns all active and configured webhook endpoints for the authenticated API key.",
)
async def get_all_webhooks(
    current_key: ApiKeyRecord = Depends(verify_api_key),
    db: AsyncConnection = Depends(get_db),
) -> list[WebhookResponse]:
    """Lists webhooks for caller."""
    return await list_webhooks(api_key_id=current_key.id, db=db)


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
    deleted = await delete_webhook(webhook_id=webhook_id, api_key_id=current_key.id, db=db)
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
    return await list_webhook_deliveries(
        webhook_id=webhook_id,
        api_key_id=current_key.id,
        db=db,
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
    return await test_webhook_delivery(
        webhook_id=webhook_id,
        api_key_id=current_key.id,
        db=db,
    )
