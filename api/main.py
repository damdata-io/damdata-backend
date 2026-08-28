"""
FastAPI Application Entrypoint for DamData CEE Company Intelligence.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, RedirectResponse

from api.config import get_settings
from api.database import apply_migrations, close_db_pool, init_db_pool
from api.routes.health import router as health_router
from api.routes.v1 import api_v1_router
from clients.monitoring import init_sentry


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan context manager:
    - Sets up Sentry error & performance monitoring.
    - Initializes the PostgreSQL async connection pool.
    - Runs non-destructive schema migrations (ensuring tables/columns exist).
    - Closes connection pool gracefully on shutdown.
    """
    # 1. Startup
    init_sentry()
    try:
        await init_db_pool()
        await apply_migrations()
    except Exception as e:
        print(f"⚠️ [Startup Warning] Failed to initialize database: {e}")

    yield

    # 2. Shutdown
    await close_db_pool()


def create_app() -> FastAPI:
    """Factory function for FastAPI application instance."""
    settings = get_settings()

    tags_metadata = [
        {
            "name": "Companies",
            "description": "Search, filter, and inspect Polish companies (CEIDG & KRS) with full addresses and VAT White List verification.",
        },
        {
            "name": "B2B Leads Feed",
            "description": "High-velocity Change Data Capture (CDC) streaming feed of newly registered businesses tailored for outbound sales teams.",
        },
        {
            "name": "Webhooks",
            "description": "Real-time outbound event delivery signed with HMAC-SHA256 headers triggered when new businesses are registered.",
        },
    ]

    app = FastAPI(
        title=settings.PROJECT_NAME,
        version=settings.VERSION,
        description=(
            "### 🚀 DamData Enterprise REST API\n\n"
            "Official developer documentation for accessing real-time, normalized Central & Eastern European (CEE) "
            "business register data (CEIDG, KRS, MF VAT White List).\n\n"
            "**Authentication**: Pass your secret token in the `X-API-Key: dam_live_<key>` HTTP header.\n\n"
            "**Webhooks**: Receive signed HMAC-SHA256 events directly into your CRM."
        ),
        openapi_tags=tags_metadata,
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

    # Security Headers Middleware (HSTS, X-Content-Type-Options, X-Frame-Options, etc.)
    @app.middleware("http")
    async def add_security_headers(request, call_next):
        response = await call_next(request)
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"
        return response

    # Root redirect to documentation
    @app.get("/", include_in_schema=False)
    async def root():
        return RedirectResponse(url="/docs")

    # RFC 9116 Responsible Security Vulnerability Disclosure Document
    @app.get("/.well-known/security.txt", include_in_schema=False, response_class=PlainTextResponse)
    @app.get("/security.txt", include_in_schema=False, response_class=PlainTextResponse)
    async def security_txt():
        return (
            "# DamData Responsible Security & Vulnerability Disclosure Policy\n"
            "# RFC 9116 Compliant Security Document\n\n"
            "Contact: mailto:security@damdata.io\n"
            "Contact: mailto:contact@damdata.io\n"
            "Expires: 2027-12-31T23:59:59.000Z\n"
            "Preferred-Languages: pl, en\n"
            "Canonical: https://damdata.io/.well-known/security.txt\n"
            "Policy: https://damdata.io/privacy\n"
            "Hiring: https://damdata.io/\n"
        )

    # Register Routers (Healthcheck probe excluded from public docs schema)
    app.include_router(health_router, include_in_schema=False)
    app.include_router(api_v1_router)

    return app


app = create_app()
