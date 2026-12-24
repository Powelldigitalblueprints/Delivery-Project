"""Admin bootstrap env hook + payments-config MoMo availability."""

from collections.abc import Generator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.database import Base
from app.core.startup import run_admin_bootstrap
from app.modules.identity.models import Role, User, UserRole
from app.modules.money.config import MoneyConfig
from app.modules.money.service import payment_availability

NOW = datetime(2026, 12, 24, tzinfo=UTC)
PHONE = "+233598597540"


@pytest.fixture()
def factory() -> Generator[sessionmaker, None, None]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine, tables=[User.__table__, Role.__table__, UserRole.__table__]
    )
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def _seed(factory: sessionmaker, *, with_user: bool = True, with_role: bool = True) -> None:
    session: Session = factory()
    if with_user:
        session.add(
            User(id=uuid4(), phone_e164=PHONE, status="ACTIVE",
                 created_at=NOW, updated_at=NOW)
        )
    if with_role:
        session.add(Role(id=uuid4(), key="admin", created_at=NOW))
    session.commit()
    session.close()


def test_bootstrap_grants_then_idempotent(factory: sessionmaker) -> None:
    _seed(factory)
    # Local format normalises to the registered E.164 number.
    assert run_admin_bootstrap("0598597540", factory) == "granted"
    assert run_admin_bootstrap(PHONE, factory) == "already_admin"
    session = factory()
    assert len(session.scalars(select(UserRole)).all()) == 1
    session.close()


def test_bootstrap_missing_user_never_raises(factory: sessionmaker) -> None:
    _seed(factory, with_user=False)
    assert run_admin_bootstrap(PHONE, factory) == "user_not_found"


def test_bootstrap_missing_role_never_raises(factory: sessionmaker) -> None:
    _seed(factory, with_role=False)
    assert run_admin_bootstrap(PHONE, factory) == "role_not_found"


def test_bootstrap_unset_is_off(factory: sessionmaker) -> None:
    assert run_admin_bootstrap("", factory) == "unset"
    assert Settings(_env_file=None).admin_bootstrap_phone is None


def test_bootstrap_config_normalises_and_rejects_invalid() -> None:
    settings = Settings(_env_file=None, admin_bootstrap_phone="0598597540")
    assert settings.admin_bootstrap_phone == PHONE
    with pytest.raises(ValidationError):
        Settings(_env_file=None, admin_bootstrap_phone="not-a-number")


def test_momo_unavailable_under_fake_and_disabled_bachs() -> None:
    assert payment_availability(MoneyConfig(payment_provider="fake"))["momo_available"] is False
    disabled = MoneyConfig(payment_provider="bachs", bachs_enabled=False)
    assert payment_availability(disabled)["momo_available"] is False
    live = MoneyConfig(payment_provider="bachs", bachs_enabled=True)
    assert payment_availability(live)["momo_available"] is True
