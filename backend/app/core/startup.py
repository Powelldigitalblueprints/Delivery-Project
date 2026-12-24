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


def run_admin_bootstrap(phone: str | None = None, session_factory=None) -> str:
    """Idempotently grant the seeded 'admin' role to one user.

    Driven by ADMIN_BOOTSTRAP_PHONE (already normalised by Settings).
    The user must have registered and verified first; a missing user
    or role is logged and startup continues — this hook must never
    brick the pilot. Returns a status string for logs/tests:
    'unset' | 'granted' | 'already_admin' | 'user_not_found' |
    'role_not_found' | 'error'. Remove the env var after 'granted'.
    """
    if phone is None:
        from app.core.config import get_settings

        phone = get_settings().admin_bootstrap_phone
    if not phone:
        return "unset"

    from datetime import UTC, datetime
    from uuid import uuid4

    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from app.modules.identity.models import Role, User, UserRole
    from app.modules.identity.phone_numbers import normalize_ghana_mobile_number

    phone_e164 = normalize_ghana_mobile_number(phone)
    if session_factory is None:
        from app.core.database import get_session_factory

        session_factory = get_session_factory()

    session = session_factory()
    try:
        user = session.scalar(select(User).where(User.phone_e164 == phone_e164))
        if user is None:
            logger.warning(
                "ADMIN_BOOTSTRAP_PHONE set but no registered user for %s; "
                "register + verify first, then redeploy.",
                phone_e164,
            )
            return "user_not_found"
        role = session.scalar(select(Role).where(Role.key == "admin"))
        if role is None:
            logger.warning("ADMIN_BOOTSTRAP_PHONE set but seeded 'admin' role missing.")
            return "role_not_found"
        existing = session.scalar(
            select(UserRole).where(UserRole.user_id == user.id, UserRole.role_id == role.id)
        )
        if existing is not None:
            logger.info("Admin bootstrap: %s already has admin role (no-op).", phone_e164)
            return "already_admin"
        session.add(
            UserRole(
                id=uuid4(),
                user_id=user.id,
                role_id=role.id,
                granted_at=datetime.now(UTC),
                granted_by=None,
            )
        )
        try:
            session.commit()
        except IntegrityError:  # concurrent startup won the race
            session.rollback()
            logger.info("Admin bootstrap: %s already has admin role (race, no-op).", phone_e164)
            return "already_admin"
        logger.info(
            "Admin bootstrap: granted admin role to %s. "
            "Remove ADMIN_BOOTSTRAP_PHONE from the environment now.",
            phone_e164,
        )
        return "granted"
    except Exception:  # never fail startup on the bootstrap hook
        session.rollback()
        logger.exception("Admin bootstrap failed; startup continues without grant.")
        return "error"
    finally:
        session.close()
