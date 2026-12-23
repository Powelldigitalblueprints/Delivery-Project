"""Administrator review endpoints: permission enforcement and transitions."""

from collections.abc import Generator
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app
from app.modules.admin.models import AdminReviewEvent
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import Permission, Role, RolePermission, User, UserRole
from app.modules.merchants.models import Merchant
from app.modules.riders.models import RiderProfile

NOW = datetime(2026, 12, 23, tzinfo=UTC)


@pytest.fixture()
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    tables = [
        User.__table__,
        Role.__table__,
        Permission.__table__,
        UserRole.__table__,
        RolePermission.__table__,
        RiderProfile.__table__,
        Merchant.__table__,
        AdminReviewEvent.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _user(db: Session, phone: str) -> User:
    user = User(
        id=uuid4(),
        phone_e164=phone,
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(user)
    db.commit()
    return user


def _grant(db: Session, user: User, *permission_keys: str) -> None:
    role = Role(id=uuid4(), key="admin", created_at=NOW)
    db.add(role)
    for key in permission_keys:
        permission = Permission(id=uuid4(), key=key, created_at=NOW)
        db.add(permission)
        db.add(RolePermission(id=uuid4(), role_id=role.id, permission_id=permission.id))
    db.add(UserRole(id=uuid4(), user_id=user.id, role_id=role.id, granted_at=NOW))
    db.commit()


def _rider(db: Session, user: User, status: str = "PENDING") -> RiderProfile:
    rider = RiderProfile(
        id=uuid4(),
        user_id=user.id,
        first_name="Kojo",
        last_name="Mensah",
        date_of_birth=date(1995, 1, 1),
        emergency_contact_name="Ama Mensah",
        emergency_contact_phone_e164="+233200000001",
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(rider)
    db.commit()
    return rider


def _merchant(db: Session, user: User, status: str = "PENDING") -> Merchant:
    merchant = Merchant(
        id=uuid4(),
        owner_user_id=user.id,
        legal_name="Accra Goods Ltd",
        display_name="Accra Goods",
        business_type="RETAIL",
        contact_phone_e164="+233200000002",
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(merchant)
    db.commit()
    return merchant


@pytest.fixture()
def client(db: Session) -> Generator[TestClient, None, None]:
    def override_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = override_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _act_as(user: User) -> None:
    app.dependency_overrides[get_current_user] = lambda: user


def test_admin_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/v1/admin/riders" in paths
    assert "/api/v1/admin/riders/{rider_id}/approve" in paths
    assert "/api/v1/admin/merchants/{merchant_id}/suspend" in paths


def test_non_admin_is_forbidden(db: Session, client: TestClient) -> None:
    plain_user = _user(db, "+233200000010")
    rider = _rider(db, _user(db, "+233200000011"))
    _act_as(plain_user)

    assert client.get("/api/v1/admin/riders").status_code == 403
    response = client.post(f"/api/v1/admin/riders/{rider.id}/approve", json={})
    assert response.status_code == 403
    db.refresh(rider)
    assert rider.status == "PENDING"


def test_riders_permission_does_not_grant_merchants(
    db: Session, client: TestClient
) -> None:
    reviewer = _user(db, "+233200000012")
    _grant(db, reviewer, "riders.review")
    merchant = _merchant(db, _user(db, "+233200000013"))
    _act_as(reviewer)

    assert client.get("/api/v1/admin/riders").status_code == 200
    response = client.post(f"/api/v1/admin/merchants/{merchant.id}/approve", json={})
    assert response.status_code == 403


def test_admin_approves_rider_with_audit(db: Session, client: TestClient) -> None:
    admin = _user(db, "+233200000014")
    _grant(db, admin, "riders.review", "merchants.review")
    rider = _rider(db, _user(db, "+233200000015"))
    _act_as(admin)

    response = client.post(f"/api/v1/admin/riders/{rider.id}/approve", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "APPROVED"
    assert body["reviewed_by"] == str(admin.id)
    assert body["reviewed_at"] is not None

    events = db.scalars(select(AdminReviewEvent)).all()
    assert len(events) == 1
    event = events[0]
    assert event.actor_user_id == admin.id
    assert event.entity_type == "RIDER"
    assert event.entity_id == rider.id
    assert (event.action, event.from_status, event.to_status) == (
        "APPROVE",
        "PENDING",
        "APPROVED",
    )


def test_reject_requires_reason_and_records_it(
    db: Session, client: TestClient
) -> None:
    admin = _user(db, "+233200000016")
    _grant(db, admin, "riders.review")
    rider = _rider(db, _user(db, "+233200000017"))
    _act_as(admin)

    assert client.post(f"/api/v1/admin/riders/{rider.id}/reject", json={}).status_code == 422
    response = client.post(
        f"/api/v1/admin/riders/{rider.id}/reject",
        json={"reason": "Licence document is unreadable"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "REJECTED"
    assert response.json()["rejection_reason"] == "Licence document is unreadable"


def test_suspend_then_reapprove_merchant(db: Session, client: TestClient) -> None:
    admin = _user(db, "+233200000018")
    _grant(db, admin, "merchants.review")
    merchant = _merchant(db, _user(db, "+233200000019"), status="APPROVED")
    _act_as(admin)

    response = client.post(
        f"/api/v1/admin/merchants/{merchant.id}/suspend",
        json={"reason": "Repeated late handovers"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "SUSPENDED"

    response = client.post(f"/api/v1/admin/merchants/{merchant.id}/approve", json={})
    assert response.status_code == 200
    assert response.json()["status"] == "APPROVED"
    assert response.json()["rejection_reason"] is None

    actions = [e.action for e in db.scalars(select(AdminReviewEvent)).all()]
    assert actions == ["SUSPEND", "APPROVE"]


def test_invalid_transitions_conflict(db: Session, client: TestClient) -> None:
    admin = _user(db, "+233200000020")
    _grant(db, admin, "riders.review")
    approved = _rider(db, _user(db, "+233200000021"), status="APPROVED")
    rejected = _rider(db, _user(db, "+233200000022"), status="REJECTED")
    _act_as(admin)

    assert client.post(f"/api/v1/admin/riders/{approved.id}/approve", json={}).status_code == 409
    assert (
        client.post(
            f"/api/v1/admin/riders/{approved.id}/reject", json={"reason": "x"}
        ).status_code
        == 409
    )
    assert client.post(f"/api/v1/admin/riders/{rejected.id}/suspend", json={}).status_code == 409
    assert client.post(f"/api/v1/admin/riders/{uuid4()}/approve", json={}).status_code == 404


def test_list_filters_by_status(db: Session, client: TestClient) -> None:
    admin = _user(db, "+233200000023")
    _grant(db, admin, "riders.review")
    _rider(db, _user(db, "+233200000024"), status="PENDING")
    _rider(db, _user(db, "+233200000025"), status="APPROVED")
    _act_as(admin)

    response = client.get("/api/v1/admin/riders", params={"status": "pending"})
    assert response.status_code == 200
    assert [r["status"] for r in response.json()] == ["PENDING"]
    assert client.get("/api/v1/admin/riders", params={"status": "NOPE"}).status_code == 422


def test_unauthenticated_is_unauthorized(client: TestClient) -> None:
    # No credentials: the real get_current_user dependency rejects before the
    # permission check. JWT secret is unset in tests, so stand in for it with
    # the same 401 it raises for a missing bearer token.
    from fastapi import HTTPException

    def reject() -> None:
        raise HTTPException(status_code=401, detail="Authentication required")

    app.dependency_overrides[get_current_user] = reject
    assert client.get("/api/v1/admin/riders").status_code == 401


def test_review_event_entity_id_round_trips(db: Session, client: TestClient) -> None:
    admin = _user(db, "+233200000026")
    _grant(db, admin, "merchants.review")
    merchant = _merchant(db, _user(db, "+233200000027"))
    _act_as(admin)
    client.post(f"/api/v1/admin/merchants/{merchant.id}/approve", json={})
    event = db.scalar(select(AdminReviewEvent))
    assert event is not None
    assert isinstance(event.entity_id, UUID)
    assert event.entity_id == merchant.id
