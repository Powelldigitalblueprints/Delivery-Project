from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.middleware import RateLimitMiddleware, SecurityHeadersMiddleware

settings = get_settings()
configure_logging(settings.log_level)


def create_app(app_settings: Settings | None = None) -> FastAPI:
    """Build the API app; injectable settings keep hardening testable."""
    app_settings = app_settings or settings

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # Free-pilot hooks, both default off (see Settings): startup
        # migrations replace the shell step Render free doesn't offer,
        # and in-process worker threads replace the paid worker service.
        if app_settings.run_migrations_on_startup:
            from app.core.startup import run_startup_migrations

            run_startup_migrations()
        if app_settings.admin_bootstrap_phone:
            from app.core.startup import run_admin_bootstrap

            run_admin_bootstrap(app_settings.admin_bootstrap_phone)
        if app_settings.run_workers_in_process:
            from app.workers.in_process import (
                start_in_process_workers,
                stop_in_process_workers,
            )

            start_in_process_workers()
            try:
                yield
            finally:
                stop_in_process_workers()
        else:
            yield

    # Docs/OpenAPI are public surface: off in staging/production
    # unless ENABLE_API_DOCS forces them on (see Settings).
    docs_enabled = app_settings.api_docs_enabled
    app = FastAPI(
        title=app_settings.app_name,
        version="0.1.0",
        debug=app_settings.debug,
        description="API for courier delivery and merchant marketplace operations.",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    # Middleware order: last added is outermost. Security headers sit
    # outside everything so even CORS preflights and 429s carry them;
    # the rate limiter sits outside CORS so abusive sensitive-path
    # traffic is shed before any further work (it skips OPTIONS and
    # non-sensitive paths, so preflights are unaffected).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
    )
    if app_settings.rate_limit_enabled:
        app.add_middleware(
            RateLimitMiddleware,
            api_prefix=app_settings.api_v1_prefix,
            window_seconds=app_settings.rate_limit_window_seconds,
            limits={
                "auth": app_settings.rate_limit_auth_max_requests,
                "tracking": app_settings.rate_limit_tracking_max_requests,
                "uploads": app_settings.rate_limit_uploads_max_requests,
            },
            trust_proxy_headers=app_settings.rate_limit_trust_proxy_headers,
        )
    app.add_middleware(
        SecurityHeadersMiddleware,
        api_prefix=app_settings.api_v1_prefix,
        # HSTS only where the service is actually served over HTTPS
        # under a real hostname (staging pilot + production).
        hsts=app_settings.app_env in {"staging", "production"},
    )

    app.include_router(api_router, prefix=app_settings.api_v1_prefix)

    @app.get("/", tags=["system"])
    def root() -> dict[str, str]:
        return {"service": app_settings.app_name, "status": "running"}

    @app.get("/health/live", tags=["health"])
    def liveness() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/health/ready", tags=["health"])
    def readiness() -> dict[str, str]:
        # Infrastructure probes will be wired when database and Redis clients are introduced.
        return {"status": "ready", "checks": "not_configured"}

    return app


app = create_app()
