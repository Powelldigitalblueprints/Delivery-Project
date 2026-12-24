"""Startup hooks for the free pilot: migrations without a shell.

Render free has no shell and preDeployCommand is paid-only, so when
RUN_MIGRATIONS_ON_STARTUP=true the API runs `alembic upgrade head`
(idempotent) before serving. Default off: paid environments keep the
explicit migration step in docs/deploy-staging.md. A migration
failure raises and the process does not serve traffic half-migrated.
"""

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_BACKEND_DIR = Path(__file__).resolve().parents[2]


def run_startup_migrations() -> None:
    from alembic import command
    from alembic.config import Config

    config = Config(str(_BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND_DIR / "migrations"))
    logger.info("RUN_MIGRATIONS_ON_STARTUP=true: applying alembic upgrade head")
    command.upgrade(config, "head")
    logger.info("Startup migrations complete (head).")
