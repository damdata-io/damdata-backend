"""
Authentication and Key Validation Endpoints.
"""

from fastapi import APIRouter, Depends

from api.dependencies import verify_api_key
from api.schemas.auth import ApiKeyInfoResponse, ApiKeyRecord

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.get(
    "/me",
    response_model=ApiKeyInfoResponse,
    summary="Inspect Current API Key",
    description="Returns metadata, rate limits, tier, and expiration details for the provided X-API-Key.",
)
async def get_current_key_info(current_key: ApiKeyRecord = Depends(verify_api_key)) -> ApiKeyInfoResponse:
    """Returns authenticated API key metadata."""
    return ApiKeyInfoResponse(
        id=current_key.id,
        name=current_key.name,
        prefix=current_key.prefix,
        tier=current_key.tier,
        rate_limit_per_minute=current_key.rate_limit_per_minute,
        monthly_quota=current_key.monthly_quota,
        is_active=current_key.is_active,
        expires_at=current_key.expires_at,
        last_used_at=current_key.last_used_at,
        created_at=current_key.created_at,
    )
