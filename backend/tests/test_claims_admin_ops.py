"""Claims + ratings + admin ops (slice 8, design §5/§8).

Decision D4 settled 2026-12-23 (recommended package: GH₵500 declared
cap, GH₵250 included cover, 3% protection min GH₵5 to GH₵2,000,
3-business-day window, GH₵0.50/order reserve) is exercised as config
policy. 2026-12-23 is a Wednesday; 25th Friday, 28th Monday.
"""

from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.endpoints import messages as messages_endpoint
from app.core.config import Settings
from app.core.database import Base, get_db
from app.main import app
from app.modules.admin.models import (
    AdminAuditEvent,
    AdminReviewEvent,
    WithoutPinReview,
)
from app.modules.admin.ops import (
    OpsError,
    disposition_without_pin,
    force_reassign,
    force_transition,
    suspend_rider,
    unlock_code,
    without_pin_queue,
)
from app.modules.claims.models import CLAIMS_TABLES, Claim, ClaimEvent
from app.modules.claims.service import (
    ClaimAlreadyExists,
    ClaimError,
    ClaimWindowExpired,
    EvidenceRequired,
    InvalidClaimTransition,
    approve_claim,
    claim_deadline,
    claimant_payable_account,
    pay_claim,
    reject_claim,
    start_review,
    submit_claim,
)
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.courier.pricing import PricingConfig
from app.modules.courier.schemas import CourierQuoteCreate
from app.modules.courier.service import (
    DeclaredValueExceedsCap,
    ProtectionRequiresDeclaredValue,
    confirm_order,
    create_quote,
)
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.service import transition
from app.modules.deliveries.state_machine import ActorType, DeliveryStatus
from app.modules.dispatch.models import DispatchOffer, RiderAvailability, RiderLocation
from app.modules.dispatch.service import DispatchConfig, ensure_offer
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import (
    Permission,
    Role,
    RolePermission,
    User,
    UserRole,
)
from app.modules.identity.notifications import NotificationOutbox, decrypt_notification
from app.modules.jobs.comms import (
    CannedCooldown,
    CommsError,
    rate_delivery,
    send_canned_message,
)
from app.modules.jobs.models import CannedMessageLog, ContactReveal, DeliveryRating
from app.modules.jobs.service import (
    JobConfig,
    arrive_dropoff,
    arrive_pickup,
    complete_delivery,
    confirm_pickup,
    depart,
)
from app.modules.merchants.models import Merchant
from app.modules.money.config import MoneyConfig
from app.modules.money.models import MONEY_TABLES, LedgerTransaction
from app.modules.money.service import (
    PLATFORM_CLAIMS_RESERVE,
    PROVIDER_CLEARING,
    account_balance,
    post_ledger,
    prepaid_intent_for_order,
)
from app.modules.riders.models import RiderProfile, RiderVehicle
from app.modules.tracking.models import TrackingShareLink

NOW = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)  # Wednesday
PEPPER = "test-delivery-code-pepper-at-least-32-bytes"
SMS_KEY = Fernet.generate_key().decode("ascii")
CONFIG = MoneyConfig()
DISPATCH = DispatchConfig(money=CONFIG)
JOB = JobConfig(money=CONFIG)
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
        Role.__table__,
        Permission.__table__,
        UserRole.__table__,
        RolePermission.__table__,
        RiderProfile.__table__,
        RiderVehicle.__table__,
        Merchant.__table__,
        AdminReviewEvent.__table__,
        AdminAuditEvent.__table__,
        WithoutPinReview.__table__,
        DeliveryTask.__table__,
        DeliveryEvent.__table__,
        CourierQuote.__table__,
        CourierOrder.__table__,
        NotificationOutbox.__table__,
        RiderAvailability.__table__,
        RiderLocation.__table__,
        DispatchOffer.__table__,
        ContactReveal.__table__,
        CannedMessageLog.__table__,
        DeliveryRating.__table__,
        TrackingShareLink.__table__,
        *MONEY_TABLES,
        *CLAIMS_TABLES,
    ]
    Base.metadata.create_all(engine, tables=tables)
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
        phone_e164=f"+23324120{_seq:04d}",
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(user)
    db.flush()
    return user


def _grant(db: Session, user: User, *permission_keys: str) -> None:
    global _seq
    _seq += 1
    role = Role(id=uuid4(), key=f"role-{_seq}", created_at=NOW)
    db.add(role)
    for key in permission_keys:
        permission = db.scalar(select(Permission).where(Permission.key == key))
        if permission is None:
            permission = Permission(id=uuid4(), key=key, created_at=NOW)
            db.add(permission)
            db.flush()
        db.add(
            RolePermission(id=uuid4(), role_id=role.id, permission_id=permission.id)
        )
    db.add(UserRole(id=uuid4(), user_id=user.id, role_id=role.id, granted_at=NOW))
    db.flush()


def _rider(db: Session, *, status: str = "APPROVED", online: bool = False) -> RiderProfile:
    rider = RiderProfile(
        id=uuid4(),
        user_id=_user(db).id,
        first_name="Kojo",
        last_name="Mensah",
        date_of_birth=date(1995, 1, 1),
        emergency_contact_name="Ama Mensah",
        emergency_contact_phone_e164="+233200000001",
        status=status,
        created_at=NOW - timedelta(days=30),
        updated_at=NOW,
    )
    db.add(rider)
    db.flush()
    if online:
        db.add(
            RiderVehicle(
                id=uuid4(),
                rider_id=rider.id,
                vehicle_type="MOTORCYCLE",
                make="Honda",
                model="CG125",
                colour="Red",
                registration_number=f"GR-{uuid4().hex[:6]}",
                is_active=True,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        db.add(
            RiderAvailability(
                rider_id=rider.id,
                is_online=True,
                online_since=NOW,
                idle_since=NOW,
                last_latitude="5.556000",
                last_longitude="-0.182000",
                last_location_at=NOW,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        db.flush()
    return rider


def _order(db: Session, **overrides):
    """Same-point COD order: fee GH₵16, collectable GH₵368 by default."""
    sender = _user(db)
    payload = {
        "sender_name": "Ama Mensah",
        "sender_phone": "0241234567",
        "recipient_name": "Kojo Boateng",
        "recipient_phone": "0207654321",
        "pickup": {
            "address_text": "12 Oxford Street", "area": "Osu", "city": "Accra",
            "latitude": 5.5560, "longitude": -0.1820,
        },
        "dropoff": {
            "address_text": "12 Oxford Street", "area": "Osu", "city": "Accra",
            "latitude": 5.5560, "longitude": -0.1820,
        },
        "package": {
            "category": "PARCEL", "description": "Box of books",
            "weight_kg": 2.5, "size_band": "MEDIUM",
            "declared_value_pesewas": 40000,
            "prohibited_items_attested": True, "attestation_version": "v1",
        },
        "payment_method": "COD_CASH",
        "cod_amount_pesewas": 35000,
    }
    package_overrides = overrides.pop("package", {})
    payload["package"].update(package_overrides)
    payload.update(overrides)
    quote = create_quote(
        db,
        customer=sender,
        payload=CourierQuoteCreate(**payload),
        config=PricingConfig.from_settings(Settings()),
        money_config=CONFIG,
        now=NOW,
    )
    result = confirm_order(db, customer=sender, quote_id=quote.id, pepper=PEPPER, now=NOW)
    db.flush()
    task = db.get(DeliveryTask, result.order.delivery_task_id)
    return sender, result, task


def _assign(db: Session, rider: RiderProfile, result, task) -> None:
    transition(
        db, task, DeliveryStatus.ASSIGNED,
        actor_type=ActorType.RIDER, actor_user_id=rider.user_id,
        actor_rider_id=rider.id, assigned_rider_id=rider.id, now=NOW,
    )
    result.order.status = task.status
    db.flush()


def _deliver(db: Session, rider: RiderProfile, result, task, *, at: datetime = NOW,
             without_pin: bool = False) -> None:
    _assign(db, rider, result, task)
    arrive_pickup(db, task_id=task.id, rider=rider, now=at)
    confirm_pickup(
        db, task_id=task.id, rider=rider, code=result.pickup_code,
        pepper=PEPPER, config=JOB, now=at,
    )
    depart(db, task_id=task.id, rider=rider, now=at)
    arrive_dropoff(db, task_id=task.id, rider=rider, now=at)
    complete_delivery(
        db,
        task_id=task.id,
        rider=rider,
        pin=None if without_pin else result.delivery_pin,
        without_pin_reason="Recipient lost PIN, ID checked" if without_pin else None,
        proof_photo_key="proof/without-pin.jpg" if without_pin else None,
        pepper=PEPPER,
        config=JOB,
        cod_collected_pesewas=result.order.total_collectable_pesewas,
        now=at,
    )
    db.flush()


def _claim(db: Session, sender: User, result, **overrides) -> Claim:
    kwargs = {
        "sender": sender,
        "order_id": result.order.id,
        "claim_type": "DAMAGE",
        "description": "Screen cracked in transit",
        "claimed_amount_pesewas": 40000,
        "evidence_photo_keys": ["claims/photo-1.jpg"],
        "config": CONFIG,
        "now": NOW + timedelta(days=1),
    }
    kwargs.update(overrides)
    return submit_claim(db, **kwargs)


def _seed_reserve(db: Session, amount: int) -> None:
    post_ledger(
        db,
        kind="CLAIMS_RESERVE_LEVY",
        idempotency_key=f"seed-reserve:{uuid4().hex}",
        entries=[("platform:revenue:delivery", amount, 0),
                 (PLATFORM_CLAIMS_RESERVE, 0, amount)],
        now=NOW,
    )
    db.flush()


# --- Routes / migration -------------------------------------------------


def test_slice8_routes_registered() -> None:
    paths = set(app.openapi()["paths"])
    for path in (
        "/api/v1/courier/orders/{order_id}/claims",
        "/api/v1/admin/claims",
        "/api/v1/admin/claims/{claim_id}/approve",
        "/api/v1/admin/claims/{claim_id}/pay",
        "/api/v1/admin/ops/orders/{order_id}/unlock-code",
        "/api/v1/admin/ops/deliveries/{task_id}/force-transition",
        "/api/v1/admin/ops/deliveries/{task_id}/reassign",
        "/api/v1/admin/ops/without-pin",
        "/api/v1/admin/ops/contact-reveals",
        "/api/v1/deliveries/{task_id}/canned-messages",
        "/api/v1/deliveries/{task_id}/rating",
    ):
        assert path in paths


def test_migration_0014_seeds_permissions_on_0013() -> None:
    text = (
        Path(__file__).parent.parent
        / "migrations" / "versions" / "0014_claims_admin_ops.py"
    ).read_text()
    assert 'revision = "0014_claims_admin_ops"' in text
    assert 'down_revision = "0013_money_cod"' in text
    for key in ("claims.review", "claims.pay", "deliveries.ops", "deliveries.audit"):
        assert key in text


# --- Claim window / evidence / eligibility ------------------------------


def test_claim_deadline_skips_weekend() -> None:
    # Delivered Wed 23rd: Thu/Fri/Mon are the 3 business days.
    assert claim_deadline(NOW, business_days=3) == datetime(
        2026, 12, 28, 23, 59, 59, tzinfo=UTC
    )
    # Delivered Fri 25th: Mon/Tue/Wed.
    assert claim_deadline(
        datetime(2026, 12, 25, 10, tzinfo=UTC), business_days=3
    ) == datetime(2026, 12, 30, 23, 59, 59, tzinfo=UTC)


def test_claim_inside_window_and_outside_window(db: Session) -> None:
    rider = _rider(db)
    sender, result, task = _order(db)
    _deliver(db, rider, result, task)
    # Monday 28th is the last business day: inside.
    claim = _claim(db, sender, result, now=datetime(2026, 12, 28, 23, 0, tzinfo=UTC))
    assert claim.status == "SUBMITTED"
    assert claim.claim_deadline_at.replace(tzinfo=UTC) == datetime(
        2026, 12, 28, 23, 59, 59, tzinfo=UTC
    )

    sender2, result2, task2 = _order(db)
    _deliver(db, _rider(db), result2, task2)
    with pytest.raises(ClaimWindowExpired):
        _claim(db, sender2, result2, now=datetime(2026, 12, 29, 0, 1, tzinfo=UTC))


def test_claim_requires_photo_evidence(db: Session) -> None:
    sender, result, task = _order(db)
    _deliver(db, _rider(db), result, task)
    with pytest.raises(EvidenceRequired):
        _claim(db, sender, result, evidence_photo_keys=["  "])


def test_claim_only_sender_once_per_delivered_order(db: Session) -> None:
    sender, result, task = _order(db)
    with pytest.raises(ClaimError):  # still SEARCHING
        _claim(db, sender, result)
    _deliver(db, _rider(db), result, task)
    stranger = _user(db)
    with pytest.raises(ClaimError):  # non-sender sees not-found
        _claim(db, stranger, result)
    _claim(db, sender, result)
    with pytest.raises(ClaimAlreadyExists):
        _claim(db, sender, result)


# --- Caps / approval / payment ------------------------------------------


def test_included_cover_cap_and_fee_refund(db: Session) -> None:
    sender, result, task = _order(db)  # declared GH₵400, no protection
    _deliver(db, _rider(db), result, task)
    claim = _claim(db, sender, result)
    assert claim.cover_cap_pesewas == 25000  # GH₵250 included cover
    admin = _user(db)
    start_review(db, claim=claim, actor=admin, now=NOW)
    approve_claim(db, claim=claim, actor=admin, config=CONFIG, now=NOW)
    # Brief worked example shape: GH₵250 cover + GH₵16 fee refund.
    assert claim.approved_goods_pesewas == 25000
    assert claim.approved_fee_refund_pesewas == 1600
    assert claim.approved_total_pesewas == 26600


def test_declared_value_binds_below_included_cover(db: Session) -> None:
    sender, result, task = _order(
        db, package={"declared_value_pesewas": 10000}
    )
    _deliver(db, _rider(db), result, task)
    claim = _claim(db, sender, result, claimed_amount_pesewas=30000)
    assert claim.cover_cap_pesewas == 10000
    approve_claim(db, claim=claim, actor=_user(db), config=CONFIG, now=NOW)
    assert claim.approved_goods_pesewas == 10000


def test_protected_claim_pays_full_declared(db: Session) -> None:
    sender, result, task = _order(db, declared_value_protection=True)
    assert result.order.protection_fee_pesewas == 1200  # 3% of GH₵400
    _deliver(db, _rider(db), result, task)
    claim = _claim(db, sender, result)
    assert claim.cover_cap_pesewas == 40000
    approve_claim(db, claim=claim, actor=_user(db), config=CONFIG, now=NOW)
    assert claim.approved_total_pesewas == 40000 + 1600


def test_approve_draws_reserve_then_platform_and_never_double_pays(
    db: Session,
) -> None:
    sender, result, task = _order(db)
    _deliver(db, _rider(db), result, task)
    _seed_reserve(db, 10000)
    claim = _claim(db, sender, result)
    admin = _user(db)
    approve_claim(db, claim=claim, actor=admin, config=CONFIG, now=NOW)
    assert claim.reserve_draw_pesewas == 10050  # seed + GH₵0.50 levy
    assert claim.platform_shortfall_pesewas == 26600 - 10050
    assert -account_balance(db, PLATFORM_CLAIMS_RESERVE) == 0
    assert -account_balance(db, claimant_payable_account(sender.id)) == 26600

    # Replays post nothing again.
    approve_claim(db, claim=claim, actor=admin, config=CONFIG, now=NOW)
    pay_claim(db, claim=claim, actor=admin, payout_reference="MOMO-1", now=NOW)
    pay_claim(db, claim=claim, actor=admin, payout_reference="MOMO-2", now=NOW)
    approve_claim(db, claim=claim, actor=admin, config=CONFIG, now=NOW)
    assert claim.status == "PAID"
    assert claim.payout_reference == "MOMO-1"
    kinds = [tx.kind for tx in db.scalars(select(LedgerTransaction)).all()]
    assert kinds.count("CLAIM_APPROVAL") == 1
    assert kinds.count("CLAIM_PAYOUT") == 1
    assert account_balance(db, claimant_payable_account(sender.id)) == 0
    # Credit balance: money left through the provider rail.
    assert account_balance(db, PROVIDER_CLEARING) == -26600
    events = db.scalars(
        select(ClaimEvent)
        .where(ClaimEvent.claim_id == claim.id)
        .order_by(ClaimEvent.seq.asc())
    ).all()
    assert [event.to_status for event in events] == [
        "SUBMITTED", "APPROVED", "PAID",
    ]


def test_approve_above_cap_rejected(db: Session) -> None:
    sender, result, task = _order(db)
    _deliver(db, _rider(db), result, task)
    claim = _claim(db, sender, result)
    with pytest.raises(ClaimError):
        approve_claim(
            db, claim=claim, actor=_user(db),
            approved_goods_pesewas=25001, config=CONFIG, now=NOW,
        )
    with pytest.raises(ClaimError):
        approve_claim(
            db, claim=claim, actor=_user(db),
            approved_fee_refund_pesewas=1601, config=CONFIG, now=NOW,
        )
    assert claim.status == "SUBMITTED"


def test_reject_requires_reason_and_is_final(db: Session) -> None:
    sender, result, task = _order(db)
    _deliver(db, _rider(db), result, task)
    claim = _claim(db, sender, result)
    admin = _user(db)
    with pytest.raises(ClaimError):
        reject_claim(db, claim=claim, actor=admin, reason="  ", now=NOW)
    reject_claim(
        db, claim=claim, actor=admin,
        reason="Damage is packaging wear, not transit damage", now=NOW,
    )
    assert claim.status == "REJECTED"
    with pytest.raises(InvalidClaimTransition):
        approve_claim(db, claim=claim, actor=admin, config=CONFIG, now=NOW)
    with pytest.raises(InvalidClaimTransition):
        pay_claim(db, claim=claim, actor=admin, payout_reference="X", now=NOW)


# --- Protection purchase (quote-time, decision D4 (settled 2026-12-23)) ------------------


def test_protection_fee_minimum_and_acceptance_caps(db: Session) -> None:
    # 3% of GH₵100 = GH₵3, so the GH₵5 minimum binds.
    _sender, result, _task = _order(
        db,
        package={"declared_value_pesewas": 10000},
        declared_value_protection=True,
    )
    assert result.order.protection_fee_pesewas == 500
    # Protected acceptance to GH₵2,000; unprotected stops at GH₵500.
    _order(
        db,
        package={"declared_value_pesewas": 150000},
        declared_value_protection=True,
    )
    with pytest.raises(DeclaredValueExceedsCap):
        _order(db, package={"declared_value_pesewas": 50001})
    with pytest.raises(ProtectionRequiresDeclaredValue):
        _order(
            db,
            package={"declared_value_pesewas": 0},
            declared_value_protection=True,
        )


def test_protection_fee_prepaid_intent_and_reserve_settlement(
    db: Session,
) -> None:
    _sender, result, _task = _order(
        db,
        payment_method="MOMO_PREPAID",
        cod_amount_pesewas=0,
        declared_value_protection=True,
    )
    intent = prepaid_intent_for_order(db, order=result.order, config=CONFIG, now=NOW)
    assert intent.amount_pesewas == 1600 + 1200  # fee + protection

    # Recipient-pays COD: protection earns into the reserve on delivery.
    _sender2, result2, task2 = _order(db, declared_value_protection=True)
    _deliver(db, _rider(db), result2, task2)
    # GH₵0.50 levy from the fee split + GH₵12 protection fee.
    assert -account_balance(db, PLATFORM_CLAIMS_RESERVE) == 50 + 1200


# --- Code unlock ---------------------------------------------------------


def test_unlock_code_flow_with_audit(db: Session) -> None:
    _sender, result, task = _order(db)
    order = result.order
    order.delivery_pin_attempts = 5
    order.delivery_pin_locked_at = NOW
    db.flush()
    admin = _user(db)
    with pytest.raises(OpsError):  # reason required
        unlock_code(
            db, actor=admin, order_id=order.id,
            code_type="DELIVERY_PIN", reason="", now=NOW,
        )
    outcome = unlock_code(
        db, actor=admin, order_id=order.id, code_type="DELIVERY_PIN",
        reason="Recipient confirmed identity by phone", now=NOW,
    )
    assert outcome.previous_attempts == 5
    assert order.delivery_pin_attempts == 0
    assert order.delivery_pin_locked_at is None
    with pytest.raises(OpsError):  # no longer locked
        unlock_code(
            db, actor=admin, order_id=order.id, code_type="DELIVERY_PIN",
            reason="again please", now=NOW,
        )
    event = db.scalar(
        select(DeliveryEvent).where(
            DeliveryEvent.task_id == task.id,
            DeliveryEvent.actor_type == "ADMIN",
        )
    )
    assert event.event_metadata["admin_action"] == "CODE_UNLOCK"
    assert event.reason == "Recipient confirmed identity by phone"
    audit = db.scalar(
        select(AdminAuditEvent).where(AdminAuditEvent.action == "CODE_UNLOCKED")
    )
    assert audit.actor_user_id == admin.id
    assert audit.entity_id == order.id


# --- Force transitions / reassign ---------------------------------------


def _force(db: Session, admin: User, task, to_status, **kwargs):
    return force_transition(
        db,
        actor=admin,
        task_id=task.id,
        to_status=to_status,
        reason=kwargs.pop("reason", "Support intervention"),
        dispatch_config=DISPATCH,
        money_config=CONFIG,
        now=NOW,
        **kwargs,
    )


def test_force_transition_audit_and_illegal_jumps_rejected(db: Session) -> None:
    rider = _rider(db)
    _sender, result, task = _order(db)
    admin = _user(db)
    # SEARCHING -> DELIVERED would bypass PIN proof: never forced.
    with pytest.raises(OpsError):
        _force(db, admin, task, DeliveryStatus.DELIVERED)
    with pytest.raises(OpsError):
        _force(db, admin, task, DeliveryStatus.PICKED_UP)
    _assign(db, rider, result, task)
    forced = _force(db, admin, task, DeliveryStatus.SEARCHING,
                    reason="Rider bike broke down")
    assert forced.status == "SEARCHING"
    assert forced.assigned_rider_id is None
    assert result.order.status == "SEARCHING"
    event = db.scalars(
        select(DeliveryEvent)
        .where(DeliveryEvent.task_id == task.id)
        .order_by(DeliveryEvent.seq.desc())
    ).first()
    assert event.actor_type == "ADMIN"
    assert event.from_status == "ASSIGNED"
    assert event.to_status == "SEARCHING"
    assert event.reason == "Rider bike broke down"
    audit = db.scalar(
        select(AdminAuditEvent).where(
            AdminAuditEvent.action == "DELIVERY_FORCE_TRANSITION"
        )
    )
    assert audit.event_metadata["from_status"] == "ASSIGNED"
    # Terminal exits are illegal too.
    _force(db, admin, task, DeliveryStatus.CANCELLED_BY_SYSTEM,
           reason="Duplicate order")
    with pytest.raises(OpsError):
        _force(db, admin, task, DeliveryStatus.SEARCHING)


def test_force_assign_requires_approved_free_rider(db: Session) -> None:
    _sender, _result, task = _order(db)
    admin = _user(db)
    suspended = _rider(db, status="SUSPENDED")
    with pytest.raises(OpsError):
        _force(db, admin, task, DeliveryStatus.ASSIGNED, rider_id=suspended.id)
    rider = _rider(db)
    forced = _force(db, admin, task, DeliveryStatus.ASSIGNED, rider_id=rider.id)
    assert forced.assigned_rider_id == rider.id


def test_force_reassign_custody_note_and_swap(db: Session) -> None:
    rider = _rider(db)
    replacement = _rider(db)
    _sender, result, task = _order(db)
    _assign(db, rider, result, task)
    arrive_pickup(db, task_id=task.id, rider=rider, now=NOW)
    confirm_pickup(
        db, task_id=task.id, rider=rider, code=result.pickup_code,
        pepper=PEPPER, config=JOB, now=NOW,
    )
    admin = _user(db)
    with pytest.raises(OpsError):  # custody note required post-pickup
        force_reassign(
            db, actor=admin, task_id=task.id, rider_id=replacement.id,
            reason="Rider suspended", now=NOW,
        )
    forced = force_reassign(
        db, actor=admin, task_id=task.id, rider_id=replacement.id,
        reason="Rider suspended",
        custody_note="Parcel handed over at Osu office, seal intact",
        now=NOW,
    )
    assert forced.status == "PICKED_UP"
    assert forced.assigned_rider_id == replacement.id
    event = db.scalars(
        select(DeliveryEvent)
        .where(DeliveryEvent.task_id == task.id)
        .order_by(DeliveryEvent.seq.desc())
    ).first()
    assert event.event_metadata["admin_action"] == "FORCE_REASSIGN"
    assert event.event_metadata["from_rider_id"] == str(rider.id)
    assert "seal intact" in event.event_metadata["custody_note"]


# --- Without-PIN queue ----------------------------------------------------


def test_without_pin_queue_and_disposition(db: Session) -> None:
    sender, result, task = _order(db)
    _deliver(db, _rider(db), result, task, without_pin=True)
    assert task.proof_type == "WITHOUT_PIN"
    queue = without_pin_queue(db)
    assert [item.task.id for item in queue] == [task.id]
    assert queue[0].reason == "Recipient lost PIN, ID checked"
    admin = _user(db)
    review = disposition_without_pin(
        db, actor=admin, task_id=task.id, disposition="ACCEPTED",
        note="ID check and photo verified", now=NOW,
    )
    assert review.disposition == "ACCEPTED"
    assert without_pin_queue(db) == []
    assert len(without_pin_queue(db, include_dispositioned=True)) == 1
    with pytest.raises(OpsError):
        disposition_without_pin(
            db, actor=admin, task_id=task.id, disposition="ESCALATED",
            note="second look", now=NOW,
        )
    assert sender.id == result.order.customer_user_id


# --- Rider suspension effects --------------------------------------------


def test_suspension_cancels_live_offer_and_cascades(db: Session) -> None:
    first = _rider(db, online=True)
    second = _rider(db, online=True)
    _sender, _result, task = _order(db, cod_amount_pesewas=10000)
    offer = ensure_offer(db, task, config=DISPATCH, now=NOW)
    assert offer is not None
    offered_rider = first if offer.rider_id == first.id else second
    other_rider = second if offered_rider is first else first
    effects = suspend_rider(
        db, actor=_user(db), rider=offered_rider,
        reason="Repeated no-shows", dispatch_config=DISPATCH, now=NOW,
    )
    db.refresh(offer)
    assert offer.status == "CANCELLED"
    assert effects.cancelled_offer_task_id == task.id
    assert effects.cascaded_offer_rider_id == other_rider.id
    assert effects.set_offline is True
    # Suspended rider is never offered again.
    live = db.scalar(
        select(DispatchOffer).where(DispatchOffer.status == "OFFERED")
    )
    assert live.rider_id == other_rider.id


def test_suspension_releases_pre_pickup_assignment(db: Session) -> None:
    rider = _rider(db, online=True)
    replacement = _rider(db, online=True)
    _sender, result, task = _order(db, cod_amount_pesewas=10000)
    _assign(db, rider, result, task)
    effects = suspend_rider(
        db, actor=_user(db), rider=rider, reason="Fraud report",
        dispatch_config=DISPATCH, now=NOW,
    )
    assert effects.released_task_id == task.id
    assert task.status == "SEARCHING"
    assert task.assigned_rider_id is None
    assert effects.cascaded_offer_rider_id == replacement.id


def test_suspension_with_custody_flags_handover(db: Session) -> None:
    rider = _rider(db, online=True)
    _sender, result, task = _order(db)
    _assign(db, rider, result, task)
    arrive_pickup(db, task_id=task.id, rider=rider, now=NOW)
    confirm_pickup(
        db, task_id=task.id, rider=rider, code=result.pickup_code,
        pepper=PEPPER, config=JOB, now=NOW,
    )
    effects = suspend_rider(
        db, actor=_user(db), rider=rider, reason="Theft allegation",
        dispatch_config=DISPATCH, now=NOW,
    )
    assert effects.handover_required_task_id == task.id
    # Custody is not orphaned: assignment kept until force-reassign.
    assert task.assigned_rider_id == rider.id
    assert task.status == "PICKED_UP"
    event = db.scalars(
        select(DeliveryEvent)
        .where(DeliveryEvent.task_id == task.id)
        .order_by(DeliveryEvent.seq.desc())
    ).first()
    assert event.event_metadata["admin_action"] == (
        "RIDER_SUSPENSION_HANDOVER_REQUIRED"
    )


def test_suspension_requires_reason_and_approved(db: Session) -> None:
    rider = _rider(db)
    with pytest.raises(OpsError):
        suspend_rider(
            db, actor=_user(db), rider=rider, reason="",
            dispatch_config=DISPATCH, now=NOW,
        )
    pending = _rider(db, status="PENDING")
    with pytest.raises(OpsError):
        suspend_rider(
            db, actor=_user(db), rider=pending, reason="nope nope",
            dispatch_config=DISPATCH, now=NOW,
        )


# --- Canned messages + rating --------------------------------------------


def test_canned_message_sms_cooldown_and_roles(db: Session) -> None:
    rider = _rider(db)
    sender, result, task = _order(db)
    _assign(db, rider, result, task)
    rider_user = db.get(User, rider.user_id)
    log = send_canned_message(
        db, task_id=task.id, user=rider_user, template_key="RIDER_OUTSIDE",
        sms_encryption_key=SMS_KEY, now=NOW,
    )
    assert log.recipient_role == "RECIPIENT"
    outbox = db.scalars(select(NotificationOutbox)).all()
    assert len(outbox) == 1
    text = decrypt_notification(outbox[0].encrypted_payload, SMS_KEY)
    assert result.order.reference in text
    assert result.delivery_pin not in text
    with pytest.raises(CannedCooldown):
        send_canned_message(
            db, task_id=task.id, user=rider_user, template_key="RIDER_OUTSIDE",
            sms_encryption_key=SMS_KEY, now=NOW + timedelta(seconds=30),
        )
    # Sender cannot use a rider template; strangers see not-found.
    with pytest.raises(CommsError):
        send_canned_message(
            db, task_id=task.id, user=sender, template_key="RIDER_OUTSIDE",
            sms_encryption_key=SMS_KEY, now=NOW,
        )
    with pytest.raises(CommsError):
        send_canned_message(
            db, task_id=task.id, user=_user(db),
            template_key="SENDER_PACKAGE_SENT",
            sms_encryption_key=SMS_KEY, now=NOW,
        )
    send_canned_message(
        db, task_id=task.id, user=sender, template_key="SENDER_PACKAGE_SENT",
        sms_encryption_key=SMS_KEY, now=NOW,
    )
    assert len(db.scalars(select(CannedMessageLog)).all()) == 2


def test_rating_once_after_delivery_by_sender(db: Session) -> None:
    rider = _rider(db)
    sender, result, task = _order(db)
    with pytest.raises(CommsError):  # not delivered yet (also unassigned)
        rate_delivery(db, task_id=task.id, user=sender, stars=5, now=NOW)
    _deliver(db, rider, result, task)
    rider_user = db.get(User, rider.user_id)
    with pytest.raises(CommsError):
        rate_delivery(db, task_id=task.id, user=rider_user, stars=5, now=NOW)
    rating = rate_delivery(
        db, task_id=task.id, user=sender, stars=5, comment="Fast", now=NOW
    )
    assert rating.rider_id == rider.id
    # Re-rating updates the same row (one rating per delivery).
    updated = rate_delivery(db, task_id=task.id, user=sender, stars=4, now=NOW)
    assert updated.id == rating.id
    assert updated.stars == 4


# --- API: permissions, audit, end-to-end ----------------------------------


def test_admin_endpoints_permission_denials(db: Session, client: TestClient) -> None:
    plain = _user(db)
    _act_as(plain)
    assert client.get("/api/v1/admin/claims").status_code == 403
    assert client.get("/api/v1/admin/ops/locked-codes").status_code == 403
    assert client.get("/api/v1/admin/ops/without-pin").status_code == 403
    assert client.get("/api/v1/admin/ops/contact-reveals").status_code == 403
    assert client.post(
        f"/api/v1/admin/ops/orders/{uuid4()}/unlock-code",
        json={"code_type": "DELIVERY_PIN", "reason": "please unlock"},
    ).status_code == 403
    assert client.post(
        f"/api/v1/admin/ops/deliveries/{uuid4()}/force-transition",
        json={"to_status": "SEARCHING", "reason": "support"},
    ).status_code == 403

    # claims.review does not grant claims.pay or deliveries.audit.
    reviewer = _user(db)
    _grant(db, reviewer, "claims.review", "deliveries.ops")
    db.commit()
    _act_as(reviewer)
    assert client.get("/api/v1/admin/claims").status_code == 200
    assert client.post(
        f"/api/v1/admin/claims/{uuid4()}/pay",
        json={"payout_reference": "MOMO-1"},
    ).status_code == 403
    assert client.get("/api/v1/admin/ops/contact-reveals").status_code == 403


def test_contact_reveal_audit_view(db: Session, client: TestClient) -> None:
    rider = _rider(db)
    _sender, result, task = _order(db)
    db.add(
        ContactReveal(
            id=uuid4(),
            task_id=task.id,
            order_id=result.order.id,
            viewer_user_id=rider.user_id,
            viewer_role="RIDER",
            revealed_fields="sender_phone,recipient_phone",
            created_at=NOW,
        )
    )
    auditor = _user(db)
    _grant(db, auditor, "deliveries.audit")
    db.commit()
    _act_as(auditor)
    response = client.get(f"/api/v1/admin/ops/contact-reveals?task_id={task.id}")
    assert response.status_code == 200
    rows = response.json()
    assert len(rows) == 1
    assert rows[0]["revealed_fields"] == "sender_phone,recipient_phone"
    # The viewing itself is audited; no phone number is exposed.
    assert "0241234567" not in response.text
    audit = db.scalar(
        select(AdminAuditEvent).where(
            AdminAuditEvent.action == "CONTACT_REVEALS_VIEWED"
        )
    )
    assert audit.actor_user_id == auditor.id


def test_claim_api_end_to_end(db: Session, client: TestClient) -> None:
    sender, result, task = _order(db)
    # API claim uses the real clock; deliver now so the 3-business-day
    # window is open regardless of when the suite runs (fixed NOW rotted).
    _deliver(db, _rider(db), result, task, at=datetime.now(UTC))
    db.commit()
    _act_as(sender)
    response = client.post(
        f"/api/v1/courier/orders/{result.order.id}/claims",
        json={
            "claim_type": "LOSS",
            "description": "Parcel never arrived intact",
            "claimed_amount_pesewas": 40000,
            "evidence_photo_keys": ["claims/empty-box.jpg"],
        },
        headers={"Idempotency-Key": "claim-key-1"},
    )
    assert response.status_code == 201, response.text
    claim_id = response.json()["id"]
    assert response.json()["cover_cap_pesewas"] == 25000
    replay = client.post(
        f"/api/v1/courier/orders/{result.order.id}/claims",
        json={
            "claim_type": "LOSS",
            "description": "Parcel never arrived intact",
            "claimed_amount_pesewas": 40000,
            "evidence_photo_keys": ["claims/empty-box.jpg"],
        },
        headers={"Idempotency-Key": "claim-key-1"},
    )
    assert replay.json()["id"] == claim_id
    empty_evidence = client.post(
        f"/api/v1/courier/orders/{result.order.id}/claims",
        json={
            "claim_type": "LOSS", "description": "x y z",
            "claimed_amount_pesewas": 100, "evidence_photo_keys": [],
        },
    )
    assert empty_evidence.status_code == 422

    admin = _user(db)
    _grant(db, admin, "claims.review", "claims.pay")
    db.commit()
    _act_as(admin)
    assert client.get("/api/v1/admin/claims?status=SUBMITTED").status_code == 200
    approved = client.post(f"/api/v1/admin/claims/{claim_id}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["approved_total_pesewas"] == 26600
    paid = client.post(
        f"/api/v1/admin/claims/{claim_id}/pay",
        json={"payout_reference": "MOMO-REF-9"},
    )
    assert paid.json()["status"] == "PAID"
    actions = {
        event.action for event in db.scalars(select(AdminAuditEvent)).all()
    }
    assert {"CLAIMS_QUEUE_VIEWED", "CLAIM_APPROVED", "CLAIM_PAID"} <= actions


def test_admin_ops_api_unlock_force_and_suspend(
    db: Session, client: TestClient
) -> None:
    rider = _rider(db, online=True)
    replacement = _rider(db, online=True)
    _sender, result, task = _order(db, cod_amount_pesewas=10000)
    _assign(db, rider, result, task)
    result.order.pickup_code_attempts = 5
    result.order.pickup_code_locked_at = NOW
    admin = _user(db)
    _grant(db, admin, "deliveries.ops", "riders.review")
    db.commit()
    _act_as(admin)

    unlocked = client.post(
        f"/api/v1/admin/ops/orders/{result.order.id}/unlock-code",
        json={"code_type": "PICKUP_CODE", "reason": "Sender re-confirmed code"},
    )
    assert unlocked.status_code == 200, unlocked.text
    assert unlocked.json()["previous_attempts"] == 5

    illegal = client.post(
        f"/api/v1/admin/ops/deliveries/{task.id}/force-transition",
        json={"to_status": "DELIVERED", "reason": "just mark it done"},
    )
    assert illegal.status_code == 409

    # Suspension via the slice-1 route carries slice-8 effects. The
    # endpoint cascades on the real clock, so align the replacement's
    # location freshness and the search clock to it (fixtures use the
    # fixed NOW, which goes stale as real time passes it).
    real_now = datetime.now(UTC)
    availability = db.get(RiderAvailability, replacement.id)
    availability.last_location_at = real_now
    task.searching_started_at = real_now
    db.commit()
    suspended = client.post(
        f"/api/v1/admin/riders/{rider.id}/suspend",
        json={"reason": "Fraud report under review"},
    )
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["status"] == "SUSPENDED"
    effects = suspended.json()["suspension_effects"]
    assert effects["released_task_id"] == str(task.id)
    assert effects["cascaded_offer_rider_id"] == str(replacement.id)
    db.refresh(task)
    assert task.status == "SEARCHING"


def test_canned_api_templates_and_send(
    db: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    rider = _rider(db)
    sender, result, task = _order(db)
    _assign(db, rider, result, task)
    db.commit()
    monkeypatch.setattr(
        messages_endpoint,
        "get_settings",
        lambda: Settings(notification_encryption_key=SMS_KEY),
    )
    _act_as(sender)
    templates = client.get(f"/api/v1/deliveries/{task.id}/canned-messages")
    assert templates.status_code == 200
    keys = {row["key"] for row in templates.json()}
    assert "SENDER_PACKAGE_SENT" in keys
    assert "RIDER_OUTSIDE" not in keys
    sent = client.post(
        f"/api/v1/deliveries/{task.id}/canned-messages",
        json={"template_key": "SENDER_PACKAGE_SENT"},
    )
    assert sent.status_code == 201, sent.text
    _act_as(_user(db))
    assert client.get(
        f"/api/v1/deliveries/{task.id}/canned-messages"
    ).status_code == 404


def test_claim_window_anchors_on_return(db: Session) -> None:
    sender, result, task = _order(db)
    # Returned Friday 25th: window runs Mon/Tue/Wed to 30th.
    task.status = "RETURNED"
    task.returned_at = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    result.order.status = "RETURNED"
    db.flush()
    claim = _claim(db, sender, result, now=datetime(2026, 12, 30, 12, 0, tzinfo=UTC))
    assert claim.window_anchor_at.replace(tzinfo=UTC) == task.returned_at


def test_force_cancel_refunds_prepaid_escrow(db: Session) -> None:
    _sender, result, task = _order(
        db, payment_method="MOMO_PREPAID", cod_amount_pesewas=0
    )
    admin = _user(db)
    # Uncaptured prepaid cannot be forced into SEARCHING.
    with pytest.raises(OpsError):
        _force(db, admin, task, DeliveryStatus.SEARCHING)
    post_ledger(
        db,
        kind="PAYMENT_CAPTURED",
        idempotency_key=f"seed-escrow:{result.order.id}",
        entries=[(PROVIDER_CLEARING, 1600, 0),
                 (f"order:{result.order.id}:escrow", 0, 1600)],
        order_id=result.order.id,
        now=NOW,
    )
    result.order.payment_state = "PAID"
    db.flush()
    _force(db, admin, task, DeliveryStatus.SEARCHING)
    _force(db, admin, task, DeliveryStatus.CANCELLED_BY_SYSTEM,
           reason="Service area closed")
    assert task.status == "CANCELLED_BY_SYSTEM"
    # Escrow fully refunded; no sender cancel fee for platform cancel.
    assert account_balance(db, f"order:{result.order.id}:escrow") == 0
    assert result.order.cancel_fee_pesewas == 0


def test_without_pin_api_queue_and_disposition(
    db: Session, client: TestClient
) -> None:
    _sender, result, task = _order(db)
    _deliver(db, _rider(db), result, task, without_pin=True)
    admin = _user(db)
    _grant(db, admin, "deliveries.ops")
    db.commit()
    _act_as(admin)
    queue = client.get("/api/v1/admin/ops/without-pin")
    assert queue.status_code == 200
    assert [row["task_id"] for row in queue.json()] == [str(task.id)]
    done = client.post(
        f"/api/v1/admin/ops/without-pin/{task.id}/disposition",
        json={"disposition": "ESCALATED", "note": "Second without-PIN this week"},
    )
    assert done.status_code == 200, done.text
    assert done.json()["disposition"] == "ESCALATED"
    assert client.get("/api/v1/admin/ops/without-pin").json() == []
    actions = {e.action for e in db.scalars(select(AdminAuditEvent)).all()}
    assert "WITHOUT_PIN_QUEUE_VIEWED" in actions
    assert "WITHOUT_PIN_DISPOSITION" in actions
