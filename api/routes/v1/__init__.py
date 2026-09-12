"""
V1 API Router.
Separates Public Developer REST API (included in OpenAPI schema) from
Internal Web SaaS Portal endpoints (hidden from Developer Swagger docs).
"""

from fastapi import APIRouter

from api.config import get_settings
from api.routes.health import router as health_router
from api.routes.v1.alerts import router as alerts_router
from api.routes.v1.auth import router as auth_router
from api.routes.v1.billing import router as billing_router
from api.routes.v1.companies import router as companies_router
from api.routes.v1.leads import router as leads_router
from api.routes.v1.newsletter import router as newsletter_router
from api.routes.v1.support import router as support_router
from api.routes.v1.user import router as user_router
from api.routes.v1.webhooks import router as webhooks_router

api_v1_router = APIRouter(prefix="/api/v1")

# Include healthcheck probe under /api/v1/health
api_v1_router.include_router(health_router, include_in_schema=False)

# ------------------------------------------------------------------------------
# 1. Developer Public REST API Endpoints (Visible in Swagger & ReDoc)
# ------------------------------------------------------------------------------
api_v1_router.include_router(companies_router)
api_v1_router.include_router(leads_router)
api_v1_router.include_router(webhooks_router)
api_v1_router.include_router(alerts_router)

# ------------------------------------------------------------------------------
# 2. SaaS Portal & Platform Internal Endpoints (Exposed in Admin Docs)
# ------------------------------------------------------------------------------
api_v1_router.include_router(auth_router)
api_v1_router.include_router(billing_router)
api_v1_router.include_router(user_router)
api_v1_router.include_router(support_router)
api_v1_router.include_router(newsletter_router)


@api_v1_router.get(
    "/",
    summary="API v1 Root Index",
    description="Returns metadata and information about API v1 resources.",
    include_in_schema=False,
)
async def v1_root():
    """Returns basic API v1 version and active endpoints."""
    settings = get_settings()
    return {
        "message": f"Welcome to {settings.PROJECT_NAME} v1",
        "version": settings.VERSION,
        "environment": settings.ENVIRONMENT,
        "documentation": "/docs",
        "endpoints": {
            "health": "/healthz",
            "leads": f"{settings.API_V1_STR}/leads",
            "companies": f"{settings.API_V1_STR}/companies",
            "webhooks": f"{settings.API_V1_STR}/webhooks",
            "alerts": f"{settings.API_V1_STR}/alerts",
            "auth": f"{settings.API_V1_STR}/auth",
            "billing": f"{settings.API_V1_STR}/billing",
            "support": f"{settings.API_V1_STR}/support",
            "newsletter": f"{settings.API_V1_STR}/newsletter",
        },
    }
