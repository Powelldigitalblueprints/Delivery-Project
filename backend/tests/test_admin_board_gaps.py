"""F4-gap reads: board/tasks/dispatch/pricing/audit + adjacent F2/F3.

Permission-gated (deliveries.ops / deliveries.audit / riders.review,
no implicit admin), views audited, no phone numbers on the board.
"""

from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.database import Base, get_db
from app.main import app
from app.modules.admin.models import AdminAuditEvent, AdminReviewEvent
from app.modules.courier.pricing import PricingConfig
from app.modules.courier.schemas import CourierQuoteCreate
from app.modules.courier.service import confirm_order, create_quote
from app.modules.deliveries.models import DeliveryTask
from app.modules.deliveries.service import transition
from app.modules.deliveries.state_machine import ActorType, DeliveryStatus
from app.modules.dispatch.models import DispatchOffer, RiderAvailability
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import (
    Permission,
    Role,
    RolePermission,
    User,
    UserRole,
)
from app.modules.money.config import MoneyConfig
from app.modules.riders.models import RiderDocument, RiderProfile
from app.modules.tracking.service import (
    TrackingConfig,
    create_share_link,
    recipient_tracking,
    resolve_share_token,
)

NOW = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
PEPPER = "test-delivery-code-pepper-at-least-32-bytes"
_seq = 0


@pytest.fixture()
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def client(db: Session) -> Generator[TestClient, None, None]:
    def override_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = override_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _act_as(user: User) -> None:
    app.dependency_overrides[get_current_user] = lambda: user


def _user(db: Session) -> User:
    global _seq
    _seq += 1
    user = User(
        id=uuid4(),
        phone_e164=f"+23324130{_seq:04d}",
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(user)
    db.flush()
    return user


def _grant(db: Session, user: User, *keys: str) -> None:
    global _seq
    _seq += 1
    role = Role(id=uuid4(), key=f"role-{_seq}", created_at=NOW)
    db.add(role)
    for key in keys:
        permission = db.scalar(select(Permission).where(Permission.key == key))
        if permission is None:
            permission = Permission(id=uuid4(), key=key, created_at=NOW)
            db.add(permission)
            db.flush()
        db.add(RolePermission(id=uuid4(), role_id=role.id,
                              permission_id=permission.id))
    db.add(UserRole(id=uuid4(), user_id=user.id, role_id=role.id,
                    granted_at=NOW))
    db.flush()


def _rider(db: Session, *, online: bool = True) -> RiderProfile:
    rider = RiderProfile(
        id=uuid4(), user_id=_user(db).id, first_name="Kojo",
        last_name="Mensah", date_of_birth=date(1995, 1, 1),
        emergency_contact_name="Ama",
        emergency_contact_phone_e164="+233200000001", status="APPROVED",
        created_at=NOW - timedelta(days=30), updated_at=NOW,
    )
    db.add(rider)
    db.flush()
    if online:
        db.add(RiderAvailability(
            rider_id=rider.id, is_online=True, online_since=NOW,
            idle_since=NOW, last_latitude="5.556000",
            last_longitude="-0.182000",
            last_location_at=datetime.now(UTC),
            created_at=NOW, updated_at=NOW,
        ))
        db.flush()
    return rider


def _order(db: Session):
    sender = _user(db)
    payload = CourierQuoteCreate(**{
        "sender_name": "Ama Mensah", "sender_phone": "0241234567",
        "recipient_name": "Kojo Boateng", "recipient_phone": "0207654321",
        "pickup": {"address_text": "12 Oxford St", "area": "Osu",
                   "city": "Accra", "latitude": 5.556, "longitude": -0.182},
        "dropoff": {"address_text": "1 Beach Rd", "area": "Labadi",
                    "city": "Accra", "latitude": 5.564, "longitude": -0.143},
        "package": {"category": "PARCEL", "description": "Books",
                    "weight_kg": 2.5, "size_band": "MEDIUM",
                    "declared_value_pesewas": 40000,
                    "prohibited_items_attested": True,
                    "attestation_version": "v1"},
        "payment_method": "COD_CASH", "cod_amount_pesewas": 35000,
    })
    quote = create_quote(
        db, customer=sender, payload=payload,
        config=PricingConfig.from_settings(Settings()),
        money_config=MoneyConfig(), now=datetime.now(UTC),
    )
    result = confirm_order(db, customer=sender, quote_id=quote.id,
                           pepper=PEPPER, now=datetime.now(UTC))
    db.flush()
    task = db.get(DeliveryTask, result.order.delivery_task_id)
    return sender, result, task


def test_board_tasks_dispatch_pricing_and_denials(db, client) -> None:
    rider = _rider(db)
    _sender, result, task = _order(db)
    transition(
        db, task, DeliveryStatus.ASSIGNED, actor_type=ActorType.RIDER,
        actor_user_id=rider.user_id, actor_rider_id=rider.id,
        assigned_rider_id=rider.id, now=datetime.now(UTC),
    )
    db.add(DispatchOffer(
        id=uuid4(), task_id=task.id, rider_id=rider.id, status="EXPIRED",
        ring_m=2000, distance_m=900,
        offered_at=datetime.now(UTC) - timedelta(minutes=2),
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
        created_at=NOW, updated_at=NOW,
    ))
    plain = _user(db)
    db.commit()
    _act_as(plain)
    for path in ("/api/v1/admin/ops/board", "/api/v1/admin/ops/tasks",
                 f"/api/v1/admin/ops/tasks/{task.id}",
                 "/api/v1/admin/ops/dispatch-monitor",
                 "/api/v1/admin/ops/pricing-config",
                 "/api/v1/admin/ops/audit-log"):
        assert client.get(path).status_code == 403, path

    ops = _user(db)
    _grant(db, ops, "deliveries.ops")
    db.commit()
    _act_as(ops)
    board = client.get("/api/v1/admin/ops/board")
    assert board.status_code == 200, board.text
    body = board.json()
    assert body["kpis"]["online_riders"] == 1
    assert body["kpis"]["active_tasks"] == 1
    assert body["riders"][0]["name"] == "Kojo Mensah"
    assert body["riders"][0]["active_task_reference"] == result.order.reference
    assert body["tasks"][0]["reference"] == result.order.reference
    assert body["tasks"][0]["pickup"]["latitude"] == 5.556
    assert body["tasks"][0]["timeline"]
    assert "0241234567" not in board.text  # no phones on the board
    # ops does not grant audit.
    assert client.get("/api/v1/admin/ops/audit-log").status_code == 403

    tasks = client.get("/api/v1/admin/ops/tasks?status=ASSIGNED")
    assert tasks.status_code == 200
    assert tasks.json()["total"] == 1
    detail = client.get(f"/api/v1/admin/ops/tasks/{task.id}")
    assert detail.status_code == 200
    assert detail.json()["offers"][0]["status"] == "EXPIRED"
    assert client.get(f"/api/v1/admin/ops/tasks/{uuid4()}").status_code == 404

    monitor = client.get("/api/v1/admin/ops/dispatch-monitor")
    assert monitor.status_code == 200
    assert monitor.json()["expired_offers"] == 1
    assert monitor.json()["online_riders"] == 1

    pricing = client.get("/api/v1/admin/ops/pricing-config")
    assert pricing.status_code == 200
    config = pricing.json()
    assert config["base_fare_pesewas"] == 1000
    assert config["cod_rider_cash_cap_pesewas"] == 100000
    assert config["surge_enabled"] is False
    assert "secret" not in pricing.text.lower()
    # Views were audited.
    actions = set(db.scalars(select(AdminAuditEvent.action)).all())
    assert {"ADMIN_BOARD_VIEWED", "ADMIN_TASKS_VIEWED",
            "PRICING_CONFIG_VIEWED"} <= actions


def test_audit_log_unified_and_view_audited(db, client) -> None:
    actor = _user(db)
    db.add(AdminAuditEvent(
        id=uuid4(), actor_user_id=actor.id, action="FORCE_TRANSITION",
        entity_type="DELIVERY_TASK", entity_id=uuid4(), reason="support",
        event_metadata={"to": "SEARCHING"}, created_at=NOW,
    ))
    db.add(AdminReviewEvent(
        id=uuid4(), actor_user_id=actor.id, entity_type="RIDER",
        entity_id=uuid4(), action="APPROVE", from_status="PENDING",
        to_status="APPROVED", reason=None, created_at=NOW,
    ))
    auditor = _user(db)
    _grant(db, auditor, "deliveries.audit")
    db.commit()
    _act_as(auditor)
    first = client.get("/api/v1/admin/ops/audit-log")
    assert first.status_code == 200
    assert first.json()["total"] == 2
    sources = {e["source"] for e in first.json()["entries"]}
    assert sources == {"ADMIN_AUDIT", "ADMIN_REVIEW"}
    second = client.get("/api/v1/admin/ops/audit-log")
    actions = [e["action"] for e in second.json()["entries"]]
    assert "AUDIT_LOG_VIEWED" in actions  # viewing is itself audited
    filtered = client.get("/api/v1/admin/ops/audit-log?action=APPROVE")
    assert filtered.json()["total"] == 1


def test_auth_me_roles_permissions(db, client) -> None:
    user = _user(db)
    _grant(db, user, "deliveries.ops", "deliveries.audit")
    db.commit()
    _act_as(user)
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["permissions"] == ["deliveries.audit", "deliveries.ops"]
    assert me.json()["roles"]


def test_document_access_and_upload_presign_fail_closed(db, client) -> None:
    rider = _rider(db, online=False)
    document = RiderDocument(
        id=uuid4(), rider_id=rider.id, document_type="GOVERNMENT_ID",
        storage_key="rider-documents/private/id.jpg",
        original_filename="id.jpg", mime_type="image/jpeg",
        status="PENDING", created_at=NOW,
    )
    db.add(document)
    reviewer = _user(db)
    _grant(db, reviewer, "riders.review")
    plain = _user(db)
    db.commit()
    path = f"/api/v1/admin/ops/riders/{rider.id}/documents/{document.id}/access-url"
    _act_as(plain)
    assert client.post(path).status_code == 403
    _act_as(reviewer)
    response = client.post(path)
    assert response.status_code == 501
    assert response.json()["detail"]["code"] == "STORAGE_NOT_CONFIGURED"
    assert "private/id.jpg" not in response.text
    audit = db.scalar(select(AdminAuditEvent).where(
        AdminAuditEvent.action == "RIDER_DOCUMENT_ACCESS_REQUESTED"))
    assert audit is not None

    upload = client.post("/api/v1/uploads/presign", json={
        "purpose": "PROOF_PHOTO", "filename": "door.jpg",
        "mime_type": "image/jpeg",
    })
    assert upload.status_code == 501
    assert upload.json()["detail"]["code"] == "STORAGE_NOT_CONFIGURED"

    proxy = client.post("/api/v1/uploads", data={"purpose": "RIDER_DOCUMENT"},
        files={"file": ("id.pdf", b"%PDF-x", "application/pdf")})
    assert proxy.status_code == 501
    assert proxy.json()["detail"]["code"] == "STORAGE_NOT_CONFIGURED"


def test_tracking_coords_and_current_job(db, client) -> None:
    rider = _rider(db)
    _sender, result, task = _order(db)
    transition(
        db, task, DeliveryStatus.ASSIGNED, actor_type=ActorType.RIDER,
        actor_user_id=rider.user_id, actor_rider_id=rider.id,
        assigned_rider_id=rider.id, now=datetime.now(UTC),
    )
    _link, token = create_share_link(
        db, task=task, order=result.order, created_by_user_id=None,
        config=TrackingConfig(),
    )
    db.commit()
    _link, ctx = resolve_share_token(db, token)
    view = recipient_tracking(db, ctx, config=TrackingConfig())
    assert view.task_id == task.id
    assert view.pickup.latitude == 5.556
    assert view.dropoff.longitude == -0.143

    rider_user = db.get(User, rider.user_id)
    _act_as(rider_user)
    current = client.get("/api/v1/riders/me/current-job")
    assert current.status_code == 200, current.text
    body = current.json()
    assert body["task_id"] == str(task.id)
    assert body["pickup_code_attempts"] == 0
    assert body["code_max_attempts"] == 5
    assert body["cod_collection_status"] is None

    other = _rider(db, online=False)
    _act_as(db.get(User, other.user_id))
    missing = client.get("/api/v1/riders/me/current-job")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "NO_CURRENT_JOB"


def test_storage_health_admin_only(db, client) -> None:
    plain = _user(db)
    _act_as(plain)
    denied = client.post("/api/v1/uploads/admin/storage-health")
    assert denied.status_code == 403

    admin = _user(db)
    _grant(db, admin, "deliveries.ops")
    db.commit()
    _act_as(admin)
    response = client.post("/api/v1/uploads/admin/storage-health")
    # No provider configured in tests: fail closed, named code.
    assert response.status_code == 501
    assert response.json()["detail"]["code"] == "STORAGE_NOT_CONFIGURED"
