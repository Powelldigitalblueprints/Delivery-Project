from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging

settings = get_settings()
configure_logging(settings.log_level)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Free-pilot hooks, both default off (see Settings): startup
    # migrations replace the shell step Render free doesn't offer,
    # and in-process worker threads replace the paid worker service.
    if settings.run_migrations_on_startup:
        from app.core.startup import run_startup_migrations

        run_startup_migrations()
    if settings.admin_bootstrap_phone:
        from app.core.startup import run_admin_bootstrap

        run_admin_bootstrap(settings.admin_bootstrap_phone)
    if settings.run_workers_in_process:
        from app.workers.in_process import start_in_process_workers, stop_in_process_workers

        start_in_process_workers()
        try:
            yield
        finally:
            stop_in_process_workers()
    else:
        yield


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    debug=settings.debug,
    description="API for courier delivery and merchant marketplace operations.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
)

app.include_router(api_router, prefix=settings.api_v1_prefix)


@app.get("/", tags=["system"])
def root() -> dict[str, str]:
    return {"service": settings.app_name, "status": "running"}


@app.get("/health/live", tags=["health"])
def liveness() -> dict[str, str]:
    return {"status": "alive"}


@app.get("/health/ready", tags=["health"])
def readiness() -> dict[str, str]:
    # Infrastructure probes will be wired when database and Redis clients are introduced.
    return {"status": "ready", "checks": "not_configured"}
