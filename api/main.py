"""
FastAPI Application Entrypoint for DamData CEE Company Intelligence.
"""

import copy
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse

from api.config import get_settings
from api.database import apply_migrations, close_db_pool, init_db_pool
from api.dependencies import verify_docs_basic_auth
from api.limiter import rate_limiter
from api.routes.health import router as health_router
from api.routes.v1 import api_v1_router
from clients.monitoring import init_sentry


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan context manager:
    - Sets up Sentry error & performance monitoring.
    - Initializes optional Redis distributed rate limiter.
    - Initializes the PostgreSQL async connection pool.
    - Runs non-destructive schema migrations (ensuring tables/columns exist).
    - Gracefully closes Redis & connection pool on shutdown.
    """
    # 1. Startup
    init_sentry()
    settings = get_settings()
    print(f"🚀 [DamData Startup] Environment: {settings.ENVIRONMENT.upper()} (version: {settings.VERSION})")
    if settings.is_production:
        if settings.JWT_SECRET == "damdata_super_secret_jwt_signing_key_change_in_prod":
            print("🚨 [CRITICAL SECURITY WARNING] Using default demo JWT_SECRET in PRODUCTION! Set a strong secret.")
        if settings.STRIPE_SECRET_KEY and settings.STRIPE_SECRET_KEY.startswith("sk_test_"):
            print("⚠️ [Stripe Warning] Running with TEST Stripe keys (sk_test_) in PRODUCTION environment.")

    if settings.REDIS_URL and settings.REDIS_RATE_LIMIT_ENABLED:
        await rate_limiter.init_redis(settings.REDIS_URL)

    try:
        await init_db_pool()
        await apply_migrations()
    except Exception as e:
        print(f"⚠️ [Startup Warning] Failed to initialize database: {e}")

    yield

    # 2. Shutdown
    await rate_limiter.close_redis()
    await close_db_pool()


PUBLIC_TAGS_METADATA = [
    {
        "name": "Companies",
        "description": "Search, filter, and inspect Polish companies (CEIDG & KRS) with full addresses and VAT White List verification.",
    },
    {
        "name": "B2B Leads Feed",
        "description": "High-velocity Change Data Capture (CDC) streaming feed of newly registered businesses tailored for outbound sales teams.",
    },
    {
        "name": "Webhooks & Live Dispatch",
        "description": "Real-time outbound event delivery signed with HMAC-SHA256 headers triggered when new businesses are registered.",
    },
    {
        "name": "Saved Searches & Lead Alerts",
        "description": "Create automated search alerts delivering matched B2B company leads via email notifications.",
    },
]

INTERNAL_TAGS_METADATA = PUBLIC_TAGS_METADATA + [
    {
        "name": "Authentication",
        "description": "User account registration, password login, session verification, and API key provisioning.",
    },
    {
        "name": "User Dashboard",
        "description": "User profile, lead quota monitoring, admin quota resets, API key management, and webhook settings.",
    },
    {
        "name": "Billing & Subscriptions",
        "description": "Stripe checkout session initiation, customer portal redirection, upgrade simulations, and Stripe webhooks.",
    },
    {
        "name": "Support & AI Copilot",
        "description": "Customer support ticket management and AI-powered troubleshooting assistant.",
    },
    {
        "name": "Newsletter & Unsubscribe",
        "description": "Newsletter mailing list subscription and email unsubscribes.",
    },
    {
        "name": "Health",
        "description": "PostgreSQL database connection pool and system health probes.",
    },
]

PUBLIC_ROUTE_PREFIXES = (
    "/api/v1/companies",
    "/api/v1/leads",
    "/api/v1/webhooks",
    "/api/v1/alerts",
)


def create_app() -> FastAPI:
    """Factory function for FastAPI application instance."""
    settings = get_settings()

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
        openapi_tags=PUBLIC_TAGS_METADATA,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # Configure Cross-Origin Resource Sharing (CORS) - strictly whitelist trusted origins
    trusted_origins = [o for o in settings.CORS_ORIGINS if o != "*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=trusted_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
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

    # Custom public OpenAPI schema filtering (shows only B2B public endpoints)
    def custom_public_openapi():
        if app.openapi_schema:
            return app.openapi_schema

        full = get_openapi(
            title=settings.PROJECT_NAME,
            version=settings.VERSION,
            description=(
                "### 🚀 DamData Enterprise REST API\n\n"
                "Official developer documentation for accessing real-time, normalized Central & Eastern European (CEE) "
                "business register data (CEIDG, KRS, MF VAT White List).\n\n"
                "**Authentication**: Pass your secret token in the `X-API-Key: dam_live_<key>` HTTP header.\n\n"
                "**Webhooks**: Receive signed HMAC-SHA256 events directly into your CRM."
            ),
            routes=app.routes,
            tags=PUBLIC_TAGS_METADATA,
        )
        pub = copy.deepcopy(full)
        pub["paths"] = {
            path: item
            for path, item in full.get("paths", {}).items()
            if any(path.startswith(prefix) for prefix in PUBLIC_ROUTE_PREFIXES)
        }
        app.openapi_schema = pub
        return app.openapi_schema

    app.openapi = custom_public_openapi

    # --------------------------------------------------------------------------
    # Internal & Admin Documentation Routes (Full schema with SaaS & admin tools)
    # --------------------------------------------------------------------------
    app.state.internal_openapi_schema = None

    @app.get(
        "/internal/openapi.json",
        include_in_schema=False,
        dependencies=[Depends(verify_docs_basic_auth)],
    )
    @app.get(
        "/admin/openapi.json",
        include_in_schema=False,
        dependencies=[Depends(verify_docs_basic_auth)],
    )
    async def internal_openapi_json():
        """Returns full OpenAPI specification including SaaS, auth, billing, and admin endpoints."""
        if getattr(app.state, "internal_openapi_schema", None) is None:
            app.state.internal_openapi_schema = get_openapi(
                title=f"{settings.PROJECT_NAME} (Internal & Admin API)",
                version=settings.VERSION,
                description=(
                    "### 🛠️ DamData Internal Platform & Admin API Documentation\n\n"
                    "Complete interactive API schema for DamData engineering, SaaS portal, and administration.\n\n"
                    "- **Authentication**: Use `dam_user_<token>` Bearer tokens for portal operations, "
                    "or `dam_live_<key>` API keys for data endpoints.\n"
                    "- **Admin Tools**: Quota resets, billing simulation, support tickets, and webhook testing."
                ),
                routes=app.routes,
                tags=INTERNAL_TAGS_METADATA,
            )
        return JSONResponse(content=app.state.internal_openapi_schema)

    @app.get(
        "/internal/docs",
        include_in_schema=False,
        dependencies=[Depends(verify_docs_basic_auth)],
    )
    @app.get(
        "/admin/docs",
        include_in_schema=False,
        dependencies=[Depends(verify_docs_basic_auth)],
    )
    async def internal_swagger_ui_html():
        """Interactive Swagger UI displaying all platform endpoints for internal/admin use."""
        return get_swagger_ui_html(
            openapi_url="/internal/openapi.json",
            title=f"{settings.PROJECT_NAME} - Internal Swagger UI",
            swagger_js_url="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js",
            swagger_css_url="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css",
        )

    @app.get(
        "/internal/redoc",
        include_in_schema=False,
        dependencies=[Depends(verify_docs_basic_auth)],
    )
    @app.get(
        "/admin/redoc",
        include_in_schema=False,
        dependencies=[Depends(verify_docs_basic_auth)],
    )
    async def internal_redoc_html():
        """ReDoc documentation displaying all platform endpoints for internal/admin use."""
        return get_redoc_html(
            openapi_url="/internal/openapi.json",
            title=f"{settings.PROJECT_NAME} - Internal ReDoc",
        )

    return app


app = create_app()
