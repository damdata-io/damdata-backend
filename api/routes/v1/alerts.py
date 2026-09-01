"""
API Endpoints for Managing Saved Searches & Daily Lead Alerts.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from psycopg import AsyncConnection

from api.database import get_db
from api.dependencies import get_current_user
from api.schemas.alerts import (
    LeadAlertCreate,
    LeadAlertListResponse,
    LeadAlertResponse,
    LeadAlertUpdate,
)
from api.schemas.auth import UserProfileResponse
from api.services.alert_service import (
    create_user_alert,
    delete_user_alert,
    list_user_alerts,
    trigger_test_alert_email,
    update_user_alert,
)

router = APIRouter(prefix="/alerts", tags=["Saved Searches & Lead Alerts"])


@router.get(
    "",
    response_model=LeadAlertListResponse,
    summary="List Saved Search Alerts",
    description="Returns all active and paused daily lead alerts configured by the authenticated user, along with tier quota usage.",
)
async def get_my_alerts(
    current_user: UserProfileResponse = Depends(get_current_user),
    db: AsyncConnection = Depends(get_db),
) -> LeadAlertListResponse:
    """Lists saved search alerts for caller."""
    return await list_user_alerts(
        user_id=current_user.id,
        tier=current_user.tier.value if hasattr(current_user.tier, "value") else str(current_user.tier),
        db=db,
    )


@router.post(
    "",
    response_model=LeadAlertResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create Saved Search Alert",
    description="Saves a new search filter set as an automated daily/weekly email alert. Validates plan tier limits (Trial: 1, Basic: 3, Pro: 10, Enterprise: Unlimited).",
)
async def create_new_alert(
    payload: LeadAlertCreate,
    current_user: UserProfileResponse = Depends(get_current_user),
    db: AsyncConnection = Depends(get_db),
) -> LeadAlertResponse:
    """Creates a new saved lead alert."""
    return await create_user_alert(
        user_id=current_user.id,
        tier=current_user.tier.value if hasattr(current_user.tier, "value") else str(current_user.tier),
        payload=payload,
        db=db,
    )


@router.patch(
    "/{alert_id}",
    response_model=LeadAlertResponse,
    summary="Update or Toggle Saved Alert",
    description="Updates name, filters, cadence, or active status of an alert.",
)
async def patch_alert(
    alert_id: UUID,
    payload: LeadAlertUpdate,
    current_user: UserProfileResponse = Depends(get_current_user),
    db: AsyncConnection = Depends(get_db),
) -> LeadAlertResponse:
    """Updates an existing alert."""
    return await update_user_alert(
        user_id=current_user.id,
        alert_id=alert_id,
        payload=payload,
        tier=current_user.tier.value if hasattr(current_user.tier, "value") else str(current_user.tier),
        db=db,
    )


@router.delete(
    "/{alert_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete Saved Alert",
    description="Permanently deletes a saved search lead alert.",
)
async def remove_alert(
    alert_id: UUID,
    current_user: UserProfileResponse = Depends(get_current_user),
    db: AsyncConnection = Depends(get_db),
):
    """Deletes an alert."""
    deleted = await delete_user_alert(
        user_id=current_user.id,
        alert_id=alert_id,
        db=db,
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Alert with ID '{alert_id}' not found.",
        )


@router.post(
    "/{alert_id}/test",
    summary="Send Test Lead Alert Email",
    description="Instantly generates and dispatches a test sample lead digest email to the user's inbox.",
)
async def test_alert_dispatch(
    alert_id: UUID,
    current_user: UserProfileResponse = Depends(get_current_user),
    db: AsyncConnection = Depends(get_db),
):
    """Sends immediate test email digest."""
    return await trigger_test_alert_email(
        user_id=current_user.id,
        alert_id=alert_id,
        db=db,
    )
