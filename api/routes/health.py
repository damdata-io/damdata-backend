"""
Health and Readiness Probes.
"""

from datetime import UTC, datetime

from fastapi import APIRouter, Response, status

from api.config import get_settings
from api.database import check_db_health
from api.schemas.health import DatabaseHealth, HealthResponse

router = APIRouter(tags=["Health"])


@router.get(
    "/healthz",
    response_model=HealthResponse,
    summary="Kubernetes & Container Liveness/Readiness Probe",
    description="Returns current service health, server timestamp, and PostgreSQL connection latency.",
)
@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Standard Healthcheck",
    include_in_schema=False,
)
async def healthcheck(response: Response) -> HealthResponse:
    """Executes a database ping and returns overall health status."""
    settings = get_settings()
    is_db_healthy, latency_ms, db_error = await check_db_health()

    if is_db_healthy:
        db_status = "connected"
        overall_status = "healthy"
    else:
        db_status = "disconnected"
        overall_status = "degraded"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return HealthResponse(
        status=overall_status,
        app=settings.PROJECT_NAME,
        version=settings.VERSION,
        environment=settings.ENVIRONMENT,
        timestamp=datetime.now(UTC),
        database=DatabaseHealth(
            status=db_status,
            latency_ms=latency_ms,
            error=db_error,
        ),
    )
