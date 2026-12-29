"""Tracking: share link, minimal views, ETA/staleness, SMS, WS (slice 6)."""

from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketDisconnect

from app.api.v1.endpoints import tracking as tracking_endpoint
from app.core.config import Settings
from app.core.database import Base, get_db
from app.main import app
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.courier.pricing import PricingConfig
from app.modules.courier.schemas import CourierQuoteCreate
from app.modules.courier.service import confirm_order, create_quote
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.service import transition
from app.modules.deliveries.state_machine import ActorType, DeliveryStatus
from app.modules.dispatch.models import RiderAvailability
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.identity.notifications import (
    NotificationOutbox,
    decrypt_notification,
)
from app.modules.jobs.models import ContactReveal, DeliveryRating
from app.modules.riders.models import RiderDocument, RiderProfile, RiderVehicle
from app.modules.storage import PresignedDownload, StorageNotConfigured
from app.modules.tracking.models import TrackingShareLink
from app.modules.tracking.service import (
    RiderContactNotAvailable,
    TrackingConfig,
    TrackingNotFound,
    hash_token,
    notify_no_rider,
    notify_reassignment,
    notify_rider_assigned,
    recipient_tracking,
    resolve_share_token,
    reveal_rider_contact,
    revoke_share_link_for_sender,
    rotate_share_link_for_sender,
    sender_tracking_for_order,
)

NOW = datetime(2026, 12, 23, tzinfo=UTC)
PEPPER = "test-delivery-code-pepper-at-least-32-bytes"
SMS_KEY = Fernet.generate_key().decode("ascii")
CONFIG = TrackingConfig(share_base_url="https://track.example.com")
_seq = 0


@pytest.fixture()
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    tables = [
        User.__table__,
        RiderProfile.__table__,
        RiderVehicle.__table__,
        DeliveryTask.__table__,
        DeliveryEvent.__table__,
        CourierQuote.__table__,
        CourierOrder.__table__,
        NotificationOutbox.__table__,
        RiderAvailability.__table__,
        TrackingShareLink.__table__,
        DeliveryRating.__table__,
        RiderDocument.__table__,
        ContactReveal.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _user(db: Session) -> User:
    global _seq
    _seq += 1
    user = User(
        id=uuid4(),
        phone_e164=f"+23324100{_seq:04d}",
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(user)
    db.flush()
    return user


def _rider(db: Session, *, with_vehicle: bool = True) -> RiderProfile:
    rider = RiderProfile(
        id=uuid4(),
        user_id=_user(db).id,
        first_name="Kojo",
        last_name="Mensah",
        date_of_birth=date(1995, 1, 1),
        emergency_contact_name="Ama Mensah",
        emergency_contact_phone_e164="+233200000001",
        status="APPROVED",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(rider)
    db.flush()
    if with_vehicle:
        db.add(
            RiderVehicle(
                id=uuid4(),
                rider_id=rider.id,
                vehicle_type="MOTORCYCLE",
                make="Honda",
                model="XR150",
                colour="Red",
                registration_number="GR-1234-26",
                is_active=True,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        db.flush()
    return rider


def _api_now() -> datetime:
    """Wall clock for tests that cross the HTTP/WS boundary.

    The tracking endpoints read real time (no injected ``now``), and the
    share link expires 72 h after the order is confirmed. Anchoring an
    API test's order to the fixed ``NOW`` therefore rots: once real time
    passes ``NOW + 72h`` the token is already expired at the endpoint
    and polling returns 404 (this bit on 2026-12-26). Service-level
    tests keep the fixed clock because they inject ``now=NOW``.
    """
    return datetime.now(UTC)


def _order(db: Session, *, sms: bool = False, now: datetime = NOW):
    sender = _user(db)
    payload = CourierQuoteCreate(
        sender_name="Ama Mensah",
        sender_phone="0241234567",
        recipient_name="Kojo Boateng",
        recipient_phone="0207654321",
        pickup={
            "address_text": "12 Oxford Street",
            "area": "Osu",
            "city": "Accra",
            "latitude": 5.5560,
            "longitude": -0.1820,
        },
        dropoff={
            "address_text": "4 Ring Road",
            "area": "East Legon",
            "city": "Accra",
            "latitude": 5.6350,
            "longitude": -0.1550,
        },
        package={
            "category": "PARCEL",
            "description": "Box of books",
            "weight_kg": 2.5,
            "size_band": "MEDIUM",
            "prohibited_items_attested": True,
            "attestation_version": "v1",
        },
        payment_method="COD_CASH",
        cod_amount_pesewas=15000,
    )
    quote = create_quote(
        db,
        customer=sender,
        payload=payload,
        config=PricingConfig.from_settings(Settings()),
        now=now,
    )
    result = confirm_order(
        db,
        customer=sender,
        quote_id=quote.id,
        pepper=PEPPER,
        sms_encryption_key=SMS_KEY if sms else None,
        tracking_config=CONFIG,
        now=now,
    )
    db.commit()
    task = db.get(DeliveryTask, result.order.delivery_task_id)
    return sender, result, task


def _assign(
    db: Session, task: DeliveryTask, rider: RiderProfile, *, now: datetime = NOW
) -> None:
    transition(
        db,
        task,
        DeliveryStatus.ASSIGNED,
        actor_type=ActorType.RIDER,
        actor_user_id=rider.user_id,
        actor_rider_id=rider.id,
        assigned_rider_id=rider.id,
        now=now,
    )
    db.commit()


def _locate(
    db: Session, rider: RiderProfile, *, at: datetime, lat=5.5600, lng=-0.1800
) -> None:
    db.add(
        RiderAvailability(
            rider_id=rider.id,
            is_online=True,
            last_latitude=lat,
            last_longitude=lng,
            last_accuracy_m=12,
            last_location_at=at,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    db.commit()


def test_confirm_creates_hashed_link_and_sms_carries_url(db: Session) -> None:
    _sender, result, _task = _order(db, sms=True)
    assert result.tracking_token
    # Frontend route /t/:token (App.tsx), NOT the API's /track/{token}.
    assert result.tracking_url == (
        f"https://track.example.com/t/{result.tracking_token}"
    )
    link = db.scalar(select(TrackingShareLink))
    assert link.token_hash == hash_token(result.tracking_token)
    assert result.tracking_token not in link.token_hash
    assert link.expires_at.replace(tzinfo=UTC) == NOW + timedelta(hours=72)
    sms = db.scalar(select(NotificationOutbox))
    message = decrypt_notification(sms.encrypted_payload, SMS_KEY)
    assert result.tracking_url in message
    assert result.delivery_pin in message


def test_recipient_view_minimal_and_eta(db: Session) -> None:
    _sender, result, task = _order(db)
    _link, ctx = resolve_share_token(db, result.tracking_token, now=NOW)
    view = recipient_tracking(db, ctx, config=CONFIG, now=NOW)
    assert view.status == "SEARCHING"
    assert view.rider is None and view.position is None
    assert view.eta_minutes is None
    assert view.dropoff_area == "East Legon"
    dumped = view.model_dump_json()
    for forbidden in ("0241234567", "0207654321", "Oxford", "Ring Road", "books"):
        assert forbidden not in dumped

    rider = _rider(db)
    _assign(db, task, rider)
    _locate(db, rider, at=NOW)
    view = recipient_tracking(db, ctx, config=CONFIG, now=NOW + timedelta(seconds=30))
    assert view.rider.first_name == "Kojo"
    assert view.rider.vehicle_registration == "GR-1234-26"
    assert view.position is not None and not view.position.is_stale
    assert view.position.age_seconds == 30
    assert view.eta_target == "PICKUP"
    assert view.eta_minutes is not None and view.eta_minutes >= 1
    assert [event.status for event in view.timeline] == ["SEARCHING", "ASSIGNED"]


def test_stale_position_has_no_eta(db: Session) -> None:
    _sender, result, task = _order(db)
    rider = _rider(db)
    _assign(db, task, rider)
    _locate(db, rider, at=NOW)
    _link, ctx = resolve_share_token(db, result.tracking_token, now=NOW)
    view = recipient_tracking(db, ctx, config=CONFIG, now=NOW + timedelta(minutes=10))
    assert view.position is not None and view.position.is_stale
    assert view.eta_minutes is None


def test_rotate_revoke_expire_and_access_count(db: Session) -> None:
    sender, result, _task = _order(db)
    link, ctx = resolve_share_token(db, result.tracking_token, now=NOW)
    resolve_share_token(db, result.tracking_token, now=NOW)
    db.commit()
    assert link.access_count == 2
    assert ctx.order.id == result.order.id

    new_link, new_token, _ctx = rotate_share_link_for_sender(
        db, order_id=result.order.id, sender=sender, config=CONFIG, now=NOW
    )
    db.commit()
    assert new_token != result.tracking_token
    with pytest.raises(TrackingNotFound):
        resolve_share_token(db, result.tracking_token, now=NOW)
    resolve_share_token(db, new_token, now=NOW)

    assert revoke_share_link_for_sender(
        db, order_id=result.order.id, sender=sender, now=NOW
    )
    db.commit()
    with pytest.raises(TrackingNotFound):
        resolve_share_token(db, new_token, now=NOW)
    assert new_link.revoked_at is not None

    _link2, token2, _ctx2 = rotate_share_link_for_sender(
        db, order_id=result.order.id, sender=sender, config=CONFIG, now=NOW
    )
    db.commit()
    with pytest.raises(TrackingNotFound):
        resolve_share_token(db, token2, now=NOW + timedelta(hours=73))
    with pytest.raises(TrackingNotFound):
        resolve_share_token(db, "not-a-real-token", now=NOW)


def test_sender_view_ownership_and_terminal_hides_position(db: Session) -> None:
    sender, result, task = _order(db)
    rider = _rider(db)
    _assign(db, task, rider)
    _locate(db, rider, at=NOW)
    view = sender_tracking_for_order(
        db, order_id=result.order.id, sender=sender, config=CONFIG, now=NOW
    )
    assert view.pickup_area == "Osu"
    assert view.share_link_expires_at is not None
    with pytest.raises(TrackingNotFound):
        sender_tracking_for_order(
            db, order_id=result.order.id, sender=_user(db), config=CONFIG, now=NOW
        )

    for status in (
        DeliveryStatus.ARRIVING_PICKUP,
        DeliveryStatus.PICKED_UP,
        DeliveryStatus.EN_ROUTE,
        DeliveryStatus.ARRIVING_DROPOFF,
        DeliveryStatus.DELIVERED,
    ):
        transition(
            db,
            task,
            status,
            actor_type=ActorType.RIDER,
            actor_user_id=rider.user_id,
            actor_rider_id=rider.id,
            proof_type="PIN" if status is DeliveryStatus.DELIVERED else None,
            now=NOW,
        )
    db.commit()
    view = sender_tracking_for_order(
        db, order_id=result.order.id, sender=sender, config=CONFIG, now=NOW
    )
    assert view.is_terminal and view.position is None and view.rider is None
    assert view.eta_minutes is None and view.proof_type == "PIN"


def test_sms_matrix_assigned_reassignment_no_rider(db: Session) -> None:
    _sender, _result, task = _order(db)
    rider = _rider(db)
    notify_rider_assigned(
        db, task=task, rider=rider, sms_encryption_key=SMS_KEY, now=NOW
    )
    notify_reassignment(db, task=task, sms_encryption_key=SMS_KEY, now=NOW)
    notify_no_rider(db, task=task, sms_encryption_key=SMS_KEY, now=NOW)
    db.commit()
    rows = db.scalars(
        select(NotificationOutbox).order_by(NotificationOutbox.created_at)
    ).all()
    assert len(rows) == 4  # assigned x2 + reassignment + no-rider
    messages = [decrypt_notification(row.encrypted_payload, SMS_KEY) for row in rows]
    assert "Kojo" in messages[0] and "GR-1234-26" in messages[0]
    assert "PIN" in messages[1]
    assert "another rider" in messages[2]
    assert "could not find a rider" in messages[3]
    # No encryption key configured: silently no SMS, like earlier slices.
    notify_rider_assigned(db, task=task, rider=rider, sms_encryption_key=None, now=NOW)
    db.commit()
    assert len(db.scalars(select(NotificationOutbox)).all()) == 4


def _client(db: Session, sender: User, monkeypatch) -> TestClient:
    monkeypatch.setattr(
        tracking_endpoint,
        "_config",
        lambda: TrackingConfig(
            share_base_url="https://track.example.com", ws_poll_seconds=0.05
        ),
    )
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: sender
    app.dependency_overrides[tracking_endpoint.optional_current_user] = lambda: sender
    return TestClient(app)


def test_api_polling_rotate_revoke(db: Session, monkeypatch) -> None:
    sender, result, _task = _order(db, now=_api_now())
    client = _client(db, sender, monkeypatch)
    try:
        response = client.get(f"/api/v1/track/{result.tracking_token}")
        assert response.status_code == 200
        assert response.json()["status"] == "SEARCHING"
        assert client.get("/api/v1/track/bogus").status_code == 404

        response = client.get(f"/api/v1/courier/orders/{result.order.id}/tracking")
        assert response.status_code == 200
        assert response.json()["pickup_area"] == "Osu"

        response = client.post(
            f"/api/v1/courier/orders/{result.order.id}/tracking-link"
        )
        assert response.status_code == 201
        new_token = response.json()["token"]
        assert client.get(f"/api/v1/track/{result.tracking_token}").status_code == 404
        assert client.get(f"/api/v1/track/{new_token}").status_code == 200

        response = client.delete(
            f"/api/v1/courier/orders/{result.order.id}/tracking-link"
        )
        assert response.json() == {"revoked": True}
        assert client.get(f"/api/v1/track/{new_token}").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_websocket_share_token_snapshot_and_status_change(
    db: Session, monkeypatch
) -> None:
    now = _api_now()
    sender, result, task = _order(db, now=now)
    rider = _rider(db)
    db.commit()  # endpoint rollback on 409 must not undo the fixture
    client = _client(db, sender, monkeypatch)
    try:
        with client.websocket_connect(
            f"/api/v1/deliveries/{task.id}/track?share_token={result.tracking_token}"
        ) as ws:
            snapshot = ws.receive_json()
            assert snapshot["type"] == "snapshot"
            assert snapshot["data"]["status"] == "SEARCHING"
            _assign(db, task, rider, now=now)
            update = ws.receive_json()
            assert update["type"] == "status_changed"
            assert update["data"]["status"] == "ASSIGNED"
            assert update["data"]["rider"]["first_name"] == "Kojo"
    finally:
        app.dependency_overrides.clear()


def test_websocket_sender_auth_and_bad_token(db: Session, monkeypatch) -> None:
    sender, result, task = _order(db, now=_api_now())
    client = _client(db, sender, monkeypatch)
    try:
        with client.websocket_connect(f"/api/v1/deliveries/{task.id}/track") as ws:
            snapshot = ws.receive_json()
            assert snapshot["data"]["order_id"] == str(result.order.id)
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                f"/api/v1/deliveries/{task.id}/track?share_token=bogus"
            ) as ws:
                ws.receive_json()
    finally:
        app.dependency_overrides.clear()


# --- Rider card: photo + rating + logged call reveal (D7) -------------------


class _FakeStorage:
    """Deterministic presign; records the keys it was asked to sign."""

    def __init__(self) -> None:
        self.signed: list[str] = []

    def presign_download(self, *, storage_key: str) -> PresignedDownload:
        self.signed.append(storage_key)
        return PresignedDownload(
            download_url=f"https://storage.example.test/{storage_key}?sig=test",
            expires_at=NOW + timedelta(minutes=15),
        )


class _BrokenStorage:
    def presign_download(self, *, storage_key: str) -> PresignedDownload:
        raise StorageNotConfigured("storage not configured")


def _photo(db: Session, rider: RiderProfile, *, status: str,
           mime_type: str = "image/jpeg", key: str = "rider_document/photo.jpg",
           at: datetime = NOW) -> None:
    db.add(
        RiderDocument(
            id=uuid4(),
            rider_id=rider.id,
            document_type="PROFILE_PHOTO",
            storage_key=key,
            original_filename="photo.jpg",
            mime_type=mime_type,
            status=status,
            created_at=at,
        )
    )
    db.commit()


def test_rider_card_photo_only_approved_image(db: Session) -> None:
    sender, result, task = _order(db)
    rider = _rider(db)
    _link, ctx = resolve_share_token(db, result.tracking_token, now=NOW)
    storage = _FakeStorage()

    # Before assignment there is no rider card at all.
    view = recipient_tracking(db, ctx, config=CONFIG, now=NOW, storage=storage)
    assert view.rider is None and storage.signed == []

    _assign(db, task, rider)
    # No photo document yet: honest null, initial-avatar fallback.
    view = recipient_tracking(db, ctx, config=CONFIG, now=NOW, storage=storage)
    assert view.rider is not None and view.rider.photo_url is None

    # Pending and PDF "photos" stay private.
    _photo(db, rider, status="PENDING", key="rider_document/pending.jpg")
    _photo(db, rider, status="APPROVED", mime_type="application/pdf",
           key="rider_document/photo.pdf", at=NOW + timedelta(minutes=1))
    view = recipient_tracking(db, ctx, config=CONFIG, now=NOW, storage=storage)
    assert view.rider.photo_url is None and storage.signed == []

    # Approved image: presigned URL in recipient + sender views, and
    # the private storage key only ever reaches the signer.
    _photo(db, rider, status="APPROVED", key="rider_document/approved.jpg",
           at=NOW + timedelta(minutes=2))
    view = recipient_tracking(db, ctx, config=CONFIG, now=NOW, storage=storage)
    assert view.rider.photo_url == (
        "https://storage.example.test/rider_document/approved.jpg?sig=test"
    )
    assert view.rider.photo_url_expires_at is not None
    sender_view = sender_tracking_for_order(
        db, order_id=result.order.id, sender=sender, config=CONFIG,
        now=NOW, storage=storage,
    )
    assert sender_view.rider.photo_url == view.rider.photo_url

    # Storage down/unconfigured degrades to no photo, never an error.
    view = recipient_tracking(
        db, ctx, config=CONFIG, now=NOW, storage=_BrokenStorage()
    )
    assert view.rider is not None and view.rider.photo_url is None
    view = recipient_tracking(db, ctx, config=CONFIG, now=NOW)
    assert view.rider.photo_url is None


def test_rider_contact_reveal_after_assignment_logged(db: Session) -> None:
    sender, result, task = _order(db)
    rider = _rider(db)
    db.commit()  # rollbacks below must not undo the rider fixture
    rider_phone = db.get(User, rider.user_id).phone_e164

    # Before assignment: 409, nothing logged, no number anywhere.
    with pytest.raises(RiderContactNotAvailable):
        reveal_rider_contact(db, order_id=result.order.id, sender=sender, now=NOW)
    db.rollback()
    assert db.scalars(select(ContactReveal)).all() == []

    _assign(db, task, rider)
    # Tracking payloads still never carry the rider's number.
    _link, ctx = resolve_share_token(db, result.tracking_token, now=NOW)
    assert rider_phone not in recipient_tracking(
        db, ctx, config=CONFIG, now=NOW
    ).model_dump_json()
    assert rider_phone not in sender_tracking_for_order(
        db, order_id=result.order.id, sender=sender, config=CONFIG, now=NOW
    ).model_dump_json()

    # Non-owner: generic 404, nothing logged.
    with pytest.raises(TrackingNotFound):
        reveal_rider_contact(
            db, order_id=result.order.id, sender=_user(db), now=NOW
        )
    db.rollback()
    assert db.scalars(select(ContactReveal)).all() == []

    # Owner after assignment: number + exactly one audit row.
    payload = reveal_rider_contact(
        db, order_id=result.order.id, sender=sender, now=NOW
    )
    db.commit()
    assert payload.phone_e164 == rider_phone
    assert payload.rider_first_name == "Kojo"
    reveals = db.scalars(select(ContactReveal)).all()
    assert len(reveals) == 1
    assert reveals[0].viewer_role == "SENDER"
    assert reveals[0].viewer_user_id == sender.id
    assert reveals[0].revealed_fields == "rider_phone"
    assert reveals[0].task_id == task.id
    assert reveals[0].order_id == result.order.id

    # After a terminal state the number hides again.
    for status in (
        DeliveryStatus.ARRIVING_PICKUP,
        DeliveryStatus.PICKED_UP,
        DeliveryStatus.EN_ROUTE,
        DeliveryStatus.ARRIVING_DROPOFF,
        DeliveryStatus.DELIVERED,
    ):
        transition(
            db, task, status, actor_type=ActorType.RIDER,
            actor_user_id=rider.user_id, actor_rider_id=rider.id,
            proof_type="PIN" if status is DeliveryStatus.DELIVERED else None,
            now=NOW,
        )
    db.commit()
    with pytest.raises(RiderContactNotAvailable):
        reveal_rider_contact(db, order_id=result.order.id, sender=sender, now=NOW)
    db.rollback()
    assert len(db.scalars(select(ContactReveal)).all()) == 1


def test_api_rider_contact_reveal(db: Session, monkeypatch) -> None:
    now = _api_now()
    sender, result, task = _order(db, now=now)
    rider = _rider(db)
    db.commit()  # endpoint rollback on 409 must not undo the fixture
    client = _client(db, sender, monkeypatch)
    try:
        # Searching: 409 with the D7 code, no reveal row.
        response = client.post(
            f"/api/v1/courier/orders/{result.order.id}/rider-contact"
        )
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "RIDER_CONTACT_NOT_AVAILABLE"
        assert db.scalars(select(ContactReveal)).all() == []

        _assign(db, task, rider, now=now)
        response = client.post(
            f"/api/v1/courier/orders/{result.order.id}/rider-contact"
        )
        assert response.status_code == 200
        body = response.json()
        assert body["phone_e164"] == db.get(User, rider.user_id).phone_e164
        assert body["rider_first_name"] == "Kojo"
        reveals = db.scalars(select(ContactReveal)).all()
        assert len(reveals) == 1 and reveals[0].viewer_role == "SENDER"
    finally:
        app.dependency_overrides.clear()
