"""
FastAPI Application Entrypoint for DamData CEE Company Intelligence.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse

from api.config import get_settings
from api.database import close_db_pool, init_db_pool
from api.routes.health import router as health_router
from api.routes.v1 import api_v1_router
from clients.monitoring import init_sentry


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan context manager:
    - Sets up Sentry error & performance monitoring.
    - Initializes the PostgreSQL async connection pool.
    - Closes connection pool gracefully on shutdown.
    """
    # 1. Startup
    init_sentry()
    try:
        await init_db_pool()
    except Exception as e:
        print(f"⚠️ [Startup Warning] Failed to connect to database immediately: {e}")

    yield

    # 2. Shutdown
    await close_db_pool()


def create_app() -> FastAPI:
    """Factory function for FastAPI application instance."""
    settings = get_settings()

    app = FastAPI(
        title=settings.PROJECT_NAME,
        version=settings.VERSION,
        description=(
            "Enterprise data engine and B2B SaaS platform providing real-time, verified newly registered "
            "company leads, CEIDG/KRS data normalization, and Ministry of Finance VAT White List enrichment."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # Configure Cross-Origin Resource Sharing (CORS)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Root redirect to documentation
    @app.get("/", include_in_schema=False)
    async def root():
        return RedirectResponse(url="/docs")

    # Register Routers
    app.include_router(health_router)
    app.include_router(api_v1_router)

    return app


app = create_app()
