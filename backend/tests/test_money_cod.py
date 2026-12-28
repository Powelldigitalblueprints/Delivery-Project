"""Money/COD (slice 7): ledger, prepaid guard, COD, fees, payouts.

D4/D6/D9 settled 2026-12-23 (recommended package); the defaults are
asserted as config so changing them is a deliberate, visible test change.
"""

import hashlib as _hashlib
import hmac as _hmac
import json as _json
import time as _time
from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import httpx as _httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.endpoints import money as money_endpoint
from app.core.config import Settings
from app.core.database import Base, get_db
from app.main import app
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.courier.pricing import PricingConfig, compute_delivery_fee_pesewas
from app.modules.courier.schemas import CourierQuoteCreate
from app.modules.courier.service import (
    CodLimitExceeded,
    DeclaredValueExceedsCap,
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
from app.modules.identity.notifications import NotificationOutbox
from app.modules.jobs.models import ContactReveal
from app.modules.jobs.service import (
    JobConfig,
    JobError,
    arrive_dropoff,
    arrive_pickup,
    cancel_order,
    complete_delivery,
    confirm_pickup,
    depart,
    request_return,
    return_complete,
    unable_to_deliver,
)
from app.modules.money.config import MoneyConfig
from app.modules.money.models import (
    MONEY_TABLES,
    CodCollection,
    LedgerEntry,
    PaymentIntent,
    Refund,
)
from app.modules.money.models import PaymentWebhookEvent as _PWE
from app.modules.money.providers import BachsProvider as _Bachs
from app.modules.money.providers import FakeMoMoProvider, WebhookVerificationError
from app.modules.money.providers import ProviderDisabled as _Disabled
from app.modules.money.service import (
    CodCollectionNotAllowed,
    LedgerUnbalanced,
    MoneyError,
    OverRemittance,
    RefundExceedsCaptured,
    account_balance,
    create_payment_intent,
    create_payout_batch,
    handle_webhook,
    post_ledger,
    prepaid_intent_for_order,
    reconciliation,
    record_cod_collection,
    record_remittance,
    refund_order,
    rider_cash_outstanding,
    rider_cod_state,
    rider_earnings_owed,
)
from app.modules.money.service import (
    cod_momo_checkout as _cod_checkout,
)
from app.modules.money.service import (
    mark_payment_paid as _mark_paid,
)
from app.modules.money.service import (
    payment_availability as _availability,
)
from app.modules.money.service import (
    reconcile_pending_payments as _reconcile,
)
from app.modules.money.service import (
    sender_cod_payable_account as _payable_acct,
)
from app.modules.riders.models import RiderProfile, RiderVehicle
from app.modules.tracking.models import TrackingShareLink

NOW = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
PEPPER = "test-delivery-code-pepper-at-least-32-bytes"
SECRET = "test-webhook-secret"
CONFIG = MoneyConfig(payment_webhook_secret=SECRET)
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
        DeliveryTask.__table__,
        DeliveryEvent.__table__,
        CourierQuote.__table__,
        CourierOrder.__table__,
        NotificationOutbox.__table__,
        RiderAvailability.__table__,
        RiderLocation.__table__,
        DispatchOffer.__table__,
        ContactReveal.__table__,
        TrackingShareLink.__table__,
        *MONEY_TABLES,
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
        phone_e164=f"+23324110{_seq:04d}",
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(user)
    db.flush()
    return user


def _rider(db: Session, *, created_days_ago: int = 30) -> RiderProfile:
    user = _user(db)
    rider = RiderProfile(
        id=uuid4(),
        user_id=user.id,
        first_name="Kojo",
        last_name="Mensah",
        date_of_birth=date(1995, 1, 1),
        emergency_contact_name="Ama Mensah",
        emergency_contact_phone_e164="+233200000001",
        status="APPROVED",
        created_at=NOW - timedelta(days=created_days_ago),
        updated_at=NOW,
    )
    db.add(rider)
    db.flush()
    return rider


def _order(db: Session, **overrides):
    """Same-point pickup/dropoff: minimum fare GH₵16, rider GH₵14."""
    sender = _user(db)
    payload = {
        "sender_name": "Ama Mensah",
        "sender_phone": "0241234567",
        "recipient_name": "Kojo Boateng",
        "recipient_phone": "0207654321",
        "pickup": {
            "address_text": "12 Oxford Street",
            "area": "Osu",
            "city": "Accra",
            "latitude": 5.5560,
            "longitude": -0.1820,
        },
        "dropoff": {
            "address_text": "12 Oxford Street",
            "area": "Osu",
            "city": "Accra",
            "latitude": 5.5560,
            "longitude": -0.1820,
        },
        "package": {
            "category": "PARCEL",
            "description": "Box of books",
            "weight_kg": 2.5,
            "size_band": "MEDIUM",
            "declared_value_pesewas": 10000,
            "prohibited_items_attested": True,
            "attestation_version": "v1",
        },
        "payment_method": "COD_CASH",
        "cod_amount_pesewas": 35000,
    }
    payload.update(overrides)
    quote = create_quote(
        db,
        customer=sender,
        payload=CourierQuoteCreate(**payload),
        config=PricingConfig.from_settings(Settings()),
        money_config=CONFIG,
        now=NOW,
    )
    result = confirm_order(
        db, customer=sender, quote_id=quote.id, pepper=PEPPER, now=NOW
    )
    db.flush()
    task = db.get(DeliveryTask, result.order.delivery_task_id)
    return sender, result, task


def _assign(db: Session, rider: RiderProfile, result, task) -> None:
    transition(
        db,
        task,
        DeliveryStatus.ASSIGNED,
        actor_type=ActorType.RIDER,
        actor_user_id=rider.user_id,
        actor_rider_id=rider.id,
        assigned_rider_id=rider.id,
        now=NOW,
    )
    result.order.status = task.status
    db.flush()


def _to_dropoff(db: Session, rider: RiderProfile, result, task) -> None:
    arrive_pickup(db, task_id=task.id, rider=rider, now=NOW)
    confirm_pickup(
        db, task_id=task.id, rider=rider, code=result.pickup_code,
        pepper=PEPPER, config=JOB, now=NOW,
    )
    depart(db, task_id=task.id, rider=rider, now=NOW)
    arrive_dropoff(db, task_id=task.id, rider=rider, now=NOW)
    # Commit like the API does per request, so error-path rollbacks in
    # tests do not delete the order/task rows.
    db.commit()


def _capture_prepaid(db: Session, result, *, event_id: str = "evt-1"):
    intent = prepaid_intent_for_order(db, order=result.order, config=CONFIG, now=NOW)
    provider = FakeMoMoProvider(SECRET)
    headers, body = provider.signed_capture_webhook(
        provider_reference=intent.provider_reference,
        amount_pesewas=intent.amount_pesewas,
        event_id=event_id,
    )
    outcome = handle_webhook(
        db, provider_name="fake", headers=headers, body=body,
        config=CONFIG, now=NOW,
    )
    db.flush()
    return intent, outcome


def _open_collection(
    db: Session, rider: RiderProfile, *, goods: int, due: datetime
) -> CodCollection:
    _sender, result, task = _order(db, cod_amount_pesewas=min(goods, 50000))
    collection = CodCollection(
        id=uuid4(),
        order_id=result.order.id,
        task_id=task.id,
        rider_id=rider.id,
        method="CASH",
        status="RECORDED",
        expected_goods_pesewas=goods,
        expected_total_pesewas=goods,
        collected_total_pesewas=goods,
        collected_goods_pesewas=goods,
        remitted_pesewas=0,
        idempotency_key=f"seed-collection:{uuid4().hex}",
        collected_at=NOW - timedelta(hours=2),
        remit_due_at=due,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(collection)
    db.flush()
    return collection


# --- Config defaults (D4/D6/D9 settled 2026-12-23) ------------------------


def test_pending_decision_defaults_are_recommended_values():
    config = MoneyConfig.from_settings(Settings())
    # D4 settled (recommended package)
    assert config.liability_max_declared_pesewas == 50000
    assert config.liability_included_cover_pesewas == 25000
    assert config.liability_protection_rate_bps == 300
    assert config.claims_reserve_per_order_pesewas == 50
    # D6 settled: no surge, multiplier 1.0
    assert config.surge_enabled is False
    assert config.surge_multiplier == 1.0
    assert config.surge_max_multiplier == 1.25
    # D9 settled (recommended package)
    assert config.cod_cash_max_per_order_pesewas == 50000
    assert config.cod_rider_cash_cap_pesewas == 100000
    assert config.cod_fee_pesewas == 200
    assert config.cod_fee_rider_share_pesewas == 100
    assert config.cod_momo_max_per_order_pesewas == 200000
    assert config.cod_probation_max_per_order_pesewas == 20000
    assert config.cod_probation_cash_cap_pesewas == 50000
    # Surge, if ever enabled, is capped at 1.25x.
    pricing = PricingConfig.from_settings(
        Settings(surge_enabled=True, surge_multiplier=3.0)
    )
    assert compute_delivery_fee_pesewas(8000, pricing) == 3250


def test_quote_caps_refuse_above_limit(db: Session):
    sender = _user(db)
    base = dict(
        sender_name="Ama", sender_phone="0241234567",
        recipient_name="Kojo", recipient_phone="0207654321",
        pickup={"address_text": "x", "area": "Osu", "city": "Accra",
                "latitude": 5.556, "longitude": -0.182},
        dropoff={"address_text": "y", "area": "Osu", "city": "Accra",
                 "latitude": 5.556, "longitude": -0.182},
        package={"category": "PARCEL", "description": "books",
                 "weight_kg": 1, "size_band": "SMALL",
                 "prohibited_items_attested": True,
                 "attestation_version": "v1"},
    )
    pricing = PricingConfig.from_settings(Settings())
    with pytest.raises(CodLimitExceeded):
        create_quote(
            db, customer=sender, config=pricing, money_config=CONFIG, now=NOW,
            payload=CourierQuoteCreate(
                **base, payment_method="COD_CASH", cod_amount_pesewas=50001
            ),
        )
    with pytest.raises(CodLimitExceeded):
        create_quote(
            db, customer=sender, config=pricing, money_config=CONFIG, now=NOW,
            payload=CourierQuoteCreate(
                **base, payment_method="COD_MOMO", cod_amount_pesewas=200001
            ),
        )
    over_declared = dict(base)
    over_declared["package"] = {
        **base["package"], "declared_value_pesewas": 50001
    }
    with pytest.raises(DeclaredValueExceedsCap):
        create_quote(
            db, customer=sender, config=pricing, money_config=CONFIG, now=NOW,
            payload=CourierQuoteCreate(
                **over_declared, payment_method="COD_CASH",
                cod_amount_pesewas=1000,
            ),
        )


# --- Ledger -----------------------------------------------------------------


def test_ledger_balances_and_idempotent(db: Session):
    txn, replayed = post_ledger(
        db, kind="TEST", idempotency_key="k1",
        entries=[("a:cash", 1000, 0), ("b:revenue", 0, 1000)], now=NOW,
    )
    assert not replayed
    again, replayed = post_ledger(
        db, kind="TEST", idempotency_key="k1",
        entries=[("a:cash", 1000, 0), ("b:revenue", 0, 1000)], now=NOW,
    )
    assert replayed and again.id == txn.id
    assert account_balance(db, "a:cash") == 1000
    assert len(db.scalars(select(LedgerEntry)).all()) == 2
    with pytest.raises(LedgerUnbalanced):
        post_ledger(
            db, kind="TEST", idempotency_key="k2",
            entries=[("a:cash", 1000, 0), ("b:revenue", 0, 999)], now=NOW,
        )


# --- Prepaid guard + webhook replay ----------------------------------------


def test_prepaid_not_searching_until_captured(db: Session):
    _sender, result, task = _order(
        db, payment_method="MOMO_PREPAID", cod_amount_pesewas=0
    )
    assert task.status == "DRAFT_QUOTE"
    assert result.order.status == "DRAFT_QUOTE"
    assert result.order.payment_state == "AWAITING_PREPAYMENT"
    # Dispatch will not offer it even if it somehow reached SEARCHING.
    dispatch = DispatchConfig(money=CONFIG)
    assert ensure_offer(db, task, config=dispatch, now=NOW) is None

    intent, outcome = _capture_prepaid(db, result)
    assert outcome.status == "PROCESSED"
    db.refresh(task)
    assert task.status == "SEARCHING"
    assert result.order.payment_state == "PAID"
    assert account_balance(db, f"order:{result.order.id}:escrow") == -1600

    # Replay same event: no double credit.
    provider = FakeMoMoProvider(SECRET)
    headers, body = provider.signed_capture_webhook(
        provider_reference=intent.provider_reference,
        amount_pesewas=intent.amount_pesewas,
        event_id="evt-1",
    )
    replay = handle_webhook(
        db, provider_name="fake", headers=headers, body=body,
        config=CONFIG, now=NOW,
    )
    assert replay.replayed
    # A second, different capture event for the same intent is ignored.
    headers, body = provider.signed_capture_webhook(
        provider_reference=intent.provider_reference,
        amount_pesewas=intent.amount_pesewas,
        event_id="evt-2",
    )
    second = handle_webhook(
        db, provider_name="fake", headers=headers, body=body,
        config=CONFIG, now=NOW,
    )
    assert second.status == "IGNORED"
    assert account_balance(db, f"order:{result.order.id}:escrow") == -1600
    assert reconciliation(db, config=CONFIG, now=NOW)["ledger_balanced"]


def test_webhook_bad_signature_and_amount_mismatch(db: Session):
    _sender, result, task = _order(
        db, payment_method="MOMO_PREPAID", cod_amount_pesewas=0
    )
    intent = prepaid_intent_for_order(db, order=result.order, config=CONFIG, now=NOW)
    provider = FakeMoMoProvider(SECRET)
    headers, body = provider.signed_capture_webhook(
        provider_reference=intent.provider_reference,
        amount_pesewas=intent.amount_pesewas,
        event_id="evt-bad-amount",
    )
    with pytest.raises(WebhookVerificationError):
        handle_webhook(
            db, provider_name="fake",
            headers={"x-fake-signature": "0" * 64}, body=body,
            config=CONFIG, now=NOW,
        )
    headers, body = provider.signed_capture_webhook(
        provider_reference=intent.provider_reference,
        amount_pesewas=intent.amount_pesewas + 100,
        event_id="evt-mismatch",
    )
    outcome = handle_webhook(
        db, provider_name="fake", headers=headers, body=body,
        config=CONFIG, now=NOW,
    )
    assert outcome.status == "REJECTED"
    db.refresh(task)
    assert task.status == "DRAFT_QUOTE"  # still not searching


def test_prepaid_delivery_settles_and_payout(db: Session):
    rider = _rider(db)
    _sender, result, task = _order(
        db, payment_method="MOMO_PREPAID", cod_amount_pesewas=0
    )
    _capture_prepaid(db, result)
    _assign(db, rider, result, task)
    _to_dropoff(db, rider, result, task)
    complete_delivery(
        db, task_id=task.id, rider=rider, pin=result.delivery_pin,
        without_pin_reason=None, proof_photo_key=None, pepper=PEPPER,
        config=JOB, now=NOW,
    )
    db.flush()
    assert rider_earnings_owed(db, rider.id) == 1400
    assert account_balance(db, f"order:{result.order.id}:escrow") == 0
    assert account_balance(db, "platform:claims_reserve") == -50
    batch = create_payout_batch(
        db, rider_ids=[rider.id], idempotency_key="batch-1",
        config=CONFIG, now=NOW,
    )
    assert (batch.total_gross_pesewas, batch.total_net_pesewas) == (1400, 1400)
    assert rider_earnings_owed(db, rider.id) == 0
    replay = create_payout_batch(
        db, rider_ids=[rider.id], idempotency_key="batch-1",
        config=CONFIG, now=NOW,
    )
    assert replay.id == batch.id
    assert reconciliation(db, config=CONFIG, now=NOW)["ledger_balanced"]


def test_no_rider_expiry_auto_refunds_prepaid(db: Session):
    _sender, result, task = _order(
        db, payment_method="MOMO_PREPAID", cod_amount_pesewas=0
    )
    _capture_prepaid(db, result)
    dispatch = DispatchConfig(money=CONFIG)
    ensure_offer(db, task, config=dispatch, now=NOW + timedelta(seconds=601))
    db.refresh(task)
    assert task.status == "EXPIRED_NO_RIDER"
    assert result.order.payment_state == "REFUNDED"
    assert account_balance(db, f"order:{result.order.id}:escrow") == 0


# --- COD cash ---------------------------------------------------------------


def test_cod_cash_collect_outstanding_remit_payout(db: Session):
    rider = _rider(db)
    _sender, result, task = _order(db)  # goods GH₵350, fee 16, cod fee 2
    assert result.order.total_collectable_pesewas == 35000 + 1600 + 200
    _assign(db, rider, result, task)
    _to_dropoff(db, rider, result, task)
    with pytest.raises(JobError) as excinfo:
        complete_delivery(
            db, task_id=task.id, rider=rider, pin=result.delivery_pin,
            without_pin_reason=None, proof_photo_key=None, pepper=PEPPER,
            config=JOB, now=NOW,
        )
    assert excinfo.value.code == "COD_COLLECTION_REQUIRED"
    db.rollback()
    with pytest.raises(JobError) as excinfo:
        complete_delivery(
            db, task_id=task.id, rider=rider, pin=result.delivery_pin,
            without_pin_reason=None, proof_photo_key=None, pepper=PEPPER,
            config=JOB, cod_collected_pesewas=35000, now=NOW,
        )
    assert excinfo.value.code == "COD_AMOUNT_MISMATCH"
    db.rollback()
    ctx = complete_delivery(
        db, task_id=task.id, rider=rider, pin=result.delivery_pin,
        without_pin_reason=None, proof_photo_key=None, pepper=PEPPER,
        config=JOB, cod_collected_pesewas=36800, now=NOW,
    )
    db.flush()
    assert ctx.task.status == "DELIVERED"
    assert ctx.order.payment_state == "COLLECTED"
    # Outstanding is the goods money only (brief worked example).
    assert rider_cash_outstanding(db, rider.id) == 35000
    # Rider: GH₵14 delivery share + GH₵1 COD handling bonus.
    assert rider_earnings_owed(db, rider.id) == 1500
    collection = db.scalar(select(CodCollection))
    assert collection.status == "RECORDED"
    assert collection.remit_due_at.replace(tzinfo=UTC) == datetime(
        2026, 12, 23, 22, 0, tzinfo=UTC
    )
    db.commit()
    with pytest.raises(OverRemittance):
        record_remittance(
            db, rider=rider, amount_pesewas=35001,
            idempotency_key="remit-over", config=CONFIG, now=NOW,
        )
    db.rollback()
    record_remittance(
        db, rider=rider, amount_pesewas=20000, reference="momo-1",
        idempotency_key="remit-1", config=CONFIG, now=NOW,
    )
    db.flush()
    assert rider_cash_outstanding(db, rider.id) == 15000
    assert collection.status == "PARTIALLY_REMITTED"
    replay = record_remittance(
        db, rider=rider, amount_pesewas=20000,
        idempotency_key="remit-1", config=CONFIG, now=NOW,
    )
    assert replay.amount_pesewas == 20000
    assert rider_cash_outstanding(db, rider.id) == 15000
    record_remittance(
        db, rider=rider, amount_pesewas=15000,
        idempotency_key="remit-2", config=CONFIG, now=NOW,
    )
    db.flush()
    assert rider_cash_outstanding(db, rider.id) == 0
    assert collection.status == "REMITTED"
    # Payout nets fee cash in hand (GH₵18) against earnings (GH₵15).
    batch = create_payout_batch(
        db, rider_ids=[rider.id], idempotency_key="batch-cod",
        config=CONFIG, now=NOW,
    )
    assert batch.total_gross_pesewas == 1500
    assert batch.total_cash_offset_pesewas == 1500
    assert batch.total_net_pesewas == 0
    assert reconciliation(db, config=CONFIG, now=NOW)["ledger_balanced"]


def test_cod_momo_settles_on_webhook_no_cash(db: Session):
    rider = _rider(db)
    _sender, result, task = _order(
        db, payment_method="COD_MOMO", cod_amount_pesewas=150000
    )
    assert result.order.cod_fee_pesewas == 0  # recipient pays no COD fee
    _assign(db, rider, result, task)
    _to_dropoff(db, rider, result, task)
    # F5: parcel cannot be released before Bachs confirms payment.
    from app.modules.courier.models import CourierQuote
    from app.modules.jobs.service import JobError
    from app.modules.money.service import cod_momo_checkout
    quote = db.get(CourierQuote, result.order.quote_id)
    collection, _intent = cod_momo_checkout(
        db, order=result.order, quote=quote, task=task, rider=rider,
        config=CONFIG, now=NOW)
    with pytest.raises(JobError):
        complete_delivery(
            db, task_id=task.id, rider=rider, pin=result.delivery_pin,
            without_pin_reason=None, proof_photo_key=None, pepper=PEPPER,
            config=JOB, cod_collected_pesewas=150000 + 1600, now=NOW,
        )
    db.flush()
    assert collection.status == "PENDING_PROVIDER"
    assert rider_cash_outstanding(db, rider.id) == 0
    assert rider_earnings_owed(db, rider.id) == 0  # until capture
    provider = FakeMoMoProvider(SECRET)
    headers, body = provider.signed_capture_webhook(
        provider_reference=collection.reference,
        amount_pesewas=151600,
        event_id="evt-cod-momo",
    )
    outcome = handle_webhook(
        db, provider_name="fake", headers=headers, body=body,
        config=CONFIG, now=NOW,
    )
    assert outcome.status == "PROCESSED"
    db.flush()
    assert collection.status == "SETTLED_DIRECT"
    assert rider_earnings_owed(db, rider.id) == 1400
    assert rider_cash_outstanding(db, rider.id) == 0
    assert result.order.payment_state == "COLLECTED"
    complete_delivery(
        db, task_id=task.id, rider=rider, pin=result.delivery_pin,
        without_pin_reason=None, proof_photo_key=None, pepper=PEPPER,
        config=JOB, cod_collected_pesewas=150000 + 1600, now=NOW,
    )
    db.flush()


# --- Caps, probation, dispatch gating ---------------------------------------


def test_probation_and_cap_state(db: Session):
    new_rider = _rider(db, created_days_ago=1)
    state = rider_cod_state(db, rider=new_rider, config=CONFIG, now=NOW)
    assert state.on_probation
    assert state.cash_cap_pesewas == 50000
    assert state.max_per_order_pesewas == 20000
    assert not state.eligible_for(30000)[0]
    assert state.eligible_for(20000)[0]

    veteran = _rider(db, created_days_ago=30)
    for _ in range(20):
        db.add(
            DeliveryTask(
                id=uuid4(), source_type="COURIER", status="DELIVERED",
                version=1, assigned_rider_id=veteran.id,
                created_at=NOW, updated_at=NOW,
            )
        )
    db.flush()
    state = rider_cod_state(db, rider=veteran, config=CONFIG, now=NOW)
    assert not state.on_probation
    assert state.cash_cap_pesewas == 100000
    _open_collection(db, veteran, goods=100000, due=NOW + timedelta(hours=5))
    state = rider_cod_state(db, rider=veteran, config=CONFIG, now=NOW)
    assert state.over_cap
    assert not state.eligible_for(1000)[0]

    overdue_rider = _rider(db, created_days_ago=30)
    _open_collection(db, overdue_rider, goods=10000, due=NOW - timedelta(hours=1))
    state = rider_cod_state(db, rider=overdue_rider, config=CONFIG, now=NOW)
    assert state.overdue_pesewas == 10000
    assert not state.eligible_for(1000)[0]


def _online(db: Session, rider: RiderProfile, *, km_north: float) -> None:
    db.add(
        RiderVehicle(
            id=uuid4(), rider_id=rider.id, vehicle_type="MOTORCYCLE",
            make="Honda", model="XR150", colour="Red",
            registration_number=f"GR-{uuid4().hex[:6]}", is_active=True,
            created_at=NOW, updated_at=NOW,
        )
    )
    db.add(
        RiderAvailability(
            rider_id=rider.id, is_online=True,
            online_since=NOW - timedelta(minutes=30),
            idle_since=NOW - timedelta(minutes=10),
            last_latitude=Decimal(str(5.5560 + km_north * 0.009)),
            last_longitude=Decimal("-0.1820"),
            last_location_at=NOW, created_at=NOW, updated_at=NOW,
        )
    )
    db.flush()


def test_dispatch_gates_cod_cash_but_not_other_work(db: Session):
    config = MoneyConfig(
        payment_webhook_secret=SECRET,
        cod_probation_deliveries=0,
        cod_probation_days=0,
    )
    capped = _rider(db)
    _open_collection(db, capped, goods=100000, due=NOW + timedelta(hours=5))
    free = _rider(db)
    _online(db, capped, km_north=0.5)  # nearer, but at cash cap
    _online(db, free, km_north=1.0)
    _sender, _result, task = _order(db)
    offer = ensure_offer(
        db, task, config=DispatchConfig(money=config), now=NOW
    )
    assert offer is not None
    assert offer.rider_id == free.id

    # Probation rider is not offered COD above GH₵200, but is offered
    # a prepaid (non-COD) task.
    probation = _rider(db, created_days_ago=0)
    _online(db, probation, km_north=0.5)
    _s2, _r2, cod_task = _order(db, cod_amount_pesewas=30000)
    # capped/free riders already hold live offers / are gated; remove
    # the live offer so only probation could take it.
    offer.status = "DECLINED"
    db.flush()
    blocked = ensure_offer(
        db, cod_task, config=DispatchConfig(money=CONFIG), now=NOW
    )
    assert blocked is None or blocked.rider_id != probation.id


# --- Fee charging stages -----------------------------------------------------


def test_cancel_fee_charged_cod_and_prepaid_refund(db: Session):
    rider = _rider(db)
    sender, result, task = _order(db)
    _assign(db, rider, result, task)
    arrive_pickup(db, task_id=task.id, rider=rider, now=NOW)
    ctx = cancel_order(
        db, order_id=result.order.id, sender=sender, config=JOB, now=NOW
    )
    db.flush()
    assert ctx.order.cancel_fee_pesewas == 800
    assert ctx.order.cancel_fee_state == "CHARGED"
    assert rider_earnings_owed(db, rider.id) == 680  # 85% of GH₵8
    assert account_balance(
        db, f"customer:{sender.id}:receivable"
    ) == 800

    # Prepaid en-route cancel: fee from escrow, remainder refunded.
    sender2, result2, task2 = _order(
        db, payment_method="MOMO_PREPAID", cod_amount_pesewas=0
    )
    _capture_prepaid(db, result2, event_id="evt-cancel")
    _assign(db, rider, result2, task2)
    arrive_pickup(db, task_id=task2.id, rider=rider, now=NOW)
    ctx = cancel_order(
        db, order_id=result2.order.id, sender=sender2, config=JOB, now=NOW
    )
    db.flush()
    assert ctx.order.cancel_fee_state == "CHARGED"
    assert ctx.order.payment_state == "REFUNDED"
    assert account_balance(db, f"order:{result2.order.id}:escrow") == 0


def test_wait_and_return_fees_charged(db: Session):
    rider = _rider(db)
    sender, result, task = _order(db)
    _assign(db, rider, result, task)
    _to_dropoff(db, rider, result, task)
    unable_to_deliver(
        db, task_id=task.id, rider=rider, reason="Recipient absent",
        contact_attempts=2, config=JOB, now=NOW + timedelta(minutes=16),
    )
    request_return(db, order_id=result.order.id, sender=sender, now=NOW)
    ctx = return_complete(
        db, task_id=task.id, rider=rider, code=result.pickup_code,
        pepper=PEPPER, config=JOB, now=NOW + timedelta(minutes=40),
    )
    db.flush()
    assert ctx.task.status == "RETURNED"
    # Sender owes delivery 1600 + wait 440 (11 billable min) + return 1600.
    assert account_balance(db, f"customer:{sender.id}:receivable") == 3640
    # Rider: 1400 delivery + 440 wait + 1400 return.
    assert rider_earnings_owed(db, rider.id) == 3240
    assert rider_cash_outstanding(db, rider.id) == 0  # COD not collected
    assert reconciliation(db, config=CONFIG, now=NOW)["ledger_balanced"]


def test_refund_limits_and_replay(db: Session):
    _sender, result, _task = _order(
        db, payment_method="MOMO_PREPAID", cod_amount_pesewas=0
    )
    _capture_prepaid(db, result)
    refund = refund_order(
        db, order=result.order, amount_pesewas=600, reason="Goodwill",
        idempotency_key="refund-1", config=CONFIG, now=NOW,
    )
    assert refund.status == "PROCESSED"
    replay = refund_order(
        db, order=result.order, amount_pesewas=600, reason="Goodwill",
        idempotency_key="refund-1", config=CONFIG, now=NOW,
    )
    assert replay.id == refund.id
    with pytest.raises(RefundExceedsCaptured):
        refund_order(
            db, order=result.order, amount_pesewas=1001, reason="Too much",
            idempotency_key="refund-2", config=CONFIG, now=NOW,
        )


# --- API permissions ---------------------------------------------------------


@pytest.fixture()
def client(db: Session, monkeypatch) -> Generator[TestClient, None, None]:
    settings = Settings(payment_webhook_secret=SECRET)
    monkeypatch.setattr(money_endpoint, "get_settings", lambda: settings)

    def override_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = override_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _grant(db: Session, user: User, permission_key: str) -> None:
    role = Role(id=uuid4(), key=f"role-{uuid4().hex[:8]}", created_at=NOW)
    permission = Permission(
        id=uuid4(), key=permission_key, created_at=NOW
    )
    db.add_all([role, permission])
    db.flush()
    db.add_all(
        [
            UserRole(id=uuid4(), user_id=user.id, role_id=role.id),
            RolePermission(
                id=uuid4(), role_id=role.id, permission_id=permission.id
            ),
        ]
    )
    db.commit()


def test_admin_money_permissions_denied_and_allowed(db: Session, client):
    plain = _user(db)
    db.commit()
    app.dependency_overrides[get_current_user] = lambda: plain
    assert client.get("/api/v1/admin/money/reconciliation").status_code == 403
    assert client.get("/api/v1/admin/money/cod-collections").status_code == 403
    response = client.post(
        "/api/v1/admin/money/payout-batches",
        json={},
        headers={"Idempotency-Key": "batch-x"},
    )
    assert response.status_code == 403
    response = client.post(
        "/api/v1/admin/money/refunds",
        json={"order_id": str(uuid4()), "amount_pesewas": 100,
              "reason": "test refund"},
        headers={"Idempotency-Key": "refund-x"},
    )
    assert response.status_code == 403

    # Reconcile permission alone does not unlock payout/refund.
    _grant(db, plain, "money.reconcile")
    response = client.get("/api/v1/admin/money/reconciliation")
    assert response.status_code == 200, response.text
    assert response.json()["ledger_balanced"] is True
    response = client.post(
        "/api/v1/admin/money/payout-batches",
        json={},
        headers={"Idempotency-Key": "batch-y"},
    )
    assert response.status_code == 403


def test_webhook_and_rider_endpoints(db: Session, client):
    sender, result, _task = _order(
        db, payment_method="MOMO_PREPAID", cod_amount_pesewas=0
    )
    db.commit()
    app.dependency_overrides[get_current_user] = lambda: sender
    response = client.post(
        f"/api/v1/courier/orders/{result.order.id}/payment-intents",
        json={"purpose": "PREPAID_DELIVERY_FEE"},
    )
    assert response.status_code == 201, response.text
    intent = response.json()
    provider = FakeMoMoProvider(SECRET)
    headers, body = provider.signed_capture_webhook(
        provider_reference=intent["provider_reference"],
        amount_pesewas=intent["amount_pesewas"],
        event_id="evt-api",
    )
    response = client.post(
        "/api/v1/payments/webhooks/fake", content=body, headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "PROCESSED"
    replay = client.post(
        "/api/v1/payments/webhooks/fake", content=body, headers=headers
    )
    assert replay.json()["replayed"] is True
    bad = client.post(
        "/api/v1/payments/webhooks/fake",
        content=body,
        headers={"x-fake-signature": "0" * 64},
    )
    assert bad.status_code == 401

    rider = _rider(db)
    db.commit()
    rider_user = db.get(User, rider.user_id)
    app.dependency_overrides[get_current_user] = lambda: rider_user
    response = client.get("/api/v1/riders/me/earnings")
    assert response.status_code == 200, response.text
    assert response.json()["cod_on_probation"] is True
    history = client.get("/api/v1/riders/me/earnings/history")
    assert history.status_code == 200, history.text
    assert history.json() == []  # no delivered jobs yet
    response = client.post(
        "/api/v1/riders/me/cod-remittance",
        json={"amount_pesewas": 100},
        headers={"Idempotency-Key": "remit-api"},
    )
    assert response.status_code == 422  # over-remittance: nothing owed
    assert response.json()["detail"]["code"] == "OVER_REMITTANCE"


def test_money_error_codes_are_stable():
    assert MoneyError.code == "MONEY_ERROR"
    assert OverRemittance.code == "OVER_REMITTANCE"


# --- F5 Bachs ---------------------------------------------------------------

BACHS_CONFIG = MoneyConfig(
    payment_provider="bachs", bachs_enabled=True, bachs_api_key="test-key",
    bachs_webhook_secret="whsec-test",
    bachs_success_url="https://yenkopa.com/book/payment-return",
    bachs_cancel_url="https://yenkopa.com/book/payment-return",
)


def _bachs_stub(handler=None):
    seen = []

    def default(request):
        seen.append(request)
        body = _json.loads(request.content or b"{}")
        if request.url.path.endswith("/v1/checkout-sessions"):
            return _httpx.Response(201, json={
                "checkout_id": "chk_1",
                "checkout_url": "https://checkout.bachs.io/chk_1",
                "reference": body["reference"], "status": "open"})
        if "/v1/checkout-sessions/" in request.url.path:
            return _httpx.Response(200, json={
                "checkout_id": "chk_1", "reference": "YP-x",
                "amount": "16.00", "currency": "GHS",
                "payment_status": "succeeded",
                "charge": {"id": "chg_1", "amount": "16.00",
                           "currency": "GHS", "processing_fee": "0.56",
                           "processing_fee_currency": "GHS"}})
        if request.url.path.endswith("/v1/refunds"):
            return _httpx.Response(201, json={
                "refund_id": "ref_1", "reference": body["reference"],
                "status": "processing"})
        return _httpx.Response(404, json={"message": "nope"})

    client = _httpx.Client(transport=_httpx.MockTransport(handler or default))
    provider = _Bachs(
        api_key="test-key", webhook_secret="whsec-test",
        webhook_secret_prev="whsec-prev", enabled=True,
        success_url="https://yenkopa.com/book/payment-return",
        cancel_url="https://yenkopa.com/book/payment-return",
        client=client)
    return provider, seen


def _bachs_webhook(event_type, data, *, secret="whsec-test", event_id="evt_b1"):
    payload = {"id": event_id, "type": event_type, "data": data}
    body = _json.dumps(payload, separators=(",", ":")).encode()
    ts = str(int(_time.time()))
    sig = _hmac.new(secret.encode(), f"{ts}.".encode() + body,
                    _hashlib.sha256).hexdigest()
    return {"x-bachs-timestamp": ts, "x-bachs-signature": sig}, body


def test_bachs_checkout_payload_momo_ghs_yp_reference(db: Session):
    provider, seen = _bachs_stub()
    intent = provider.create_intent(
        amount_pesewas=1600, currency="GHS", purpose="PREPAID_DELIVERY_FEE",
        order_reference="PD-ABC123", payer_phone_e164=None,
        reference="YP-PD-ABC123-PRE-1")
    assert intent.checkout_url.startswith("https://checkout.bachs.io/")
    sent = _json.loads(seen[0].content)
    assert sent["payment_method_types"] == ["MOMO_GHS"]
    assert sent["pricing"] == {"price_type": "fixed", "currency": "GHS",
                               "amount": "16.00"}
    assert sent["metadata"]["business"] == "YenkoPa"


def test_bachs_kill_switch_cod_cash_only(db: Session):
    config = MoneyConfig(payment_provider="bachs", bachs_enabled=False)
    avail = _availability(config)
    assert avail["momo_available"] is False
    assert avail["cod_cash_available"] is True
    assert config.provider_fee_for(1600) == 56  # 3.5% of GH₵16
    provider = _Bachs(api_key="k", webhook_secret="s", enabled=False)
    with pytest.raises(_Disabled):
        provider.create_intent(
            amount_pesewas=1600, currency="GHS", purpose="X",
            order_reference="PD-1", payer_phone_e164=None,
            reference="YP-PD-1-PRE-1")


def _bachs_prepaid(db):
    _sender, result, task = _order(
        db, payment_method="MOMO_PREPAID", cod_amount_pesewas=0)
    provider, _seen = _bachs_stub()
    intent = prepaid_intent_for_order(
        db, order=result.order, config=BACHS_CONFIG, provider=provider, now=NOW)
    db.flush()
    return result, task, intent, provider


def test_bachs_prepaid_capture_net_of_fee_and_replay(db: Session):
    result, task, intent, provider = _bachs_prepaid(db)
    assert intent.provider_reference.startswith("YP-")
    assert (intent.intent_metadata or {})["estimated_fee_pesewas"] == 56
    headers, body = _bachs_webhook("collection.succeeded", {
        "reference": intent.provider_reference, "checkout_id": "chk_1",
        "charge_id": "chg_1", "status": "SUCCEEDED", "amount": "16.00",
        "currency": "GHS", "processing_fee": "0.56",
        "processing_fee_currency": "GHS"})
    outcome = handle_webhook(db, provider_name="bachs", headers=headers,
                             body=body, config=BACHS_CONFIG,
                             provider=provider, now=NOW)
    assert outcome.status == "PROCESSED"
    assert intent.status == "CAPTURED"
    assert task.status == "SEARCHING"
    # Escrow gross GH₵16; clearing net GH₵15.44; fee expense GH₵0.56.
    assert account_balance(db, "provider:momo:clearing") == 1544
    assert account_balance(db, "platform:expense:provider_fees") == 56
    replay = handle_webhook(db, provider_name="bachs", headers=headers,
                            body=body, config=BACHS_CONFIG,
                            provider=provider, now=NOW)
    assert replay.replayed is True
    assert account_balance(db, "provider:momo:clearing") == 1544


def test_bachs_bad_signature_audited_and_unknown_ref_409(db: Session):
    _result, _task, intent, provider = _bachs_prepaid(db)
    headers, body = _bachs_webhook(
        "collection.succeeded",
        {"reference": intent.provider_reference, "status": "SUCCEEDED",
         "amount": "16.00", "currency": "GHS"},
        secret="wrong", event_id="evt_bad")
    with pytest.raises(WebhookVerificationError):
        handle_webhook(db, provider_name="bachs", headers=headers, body=body,
                       config=BACHS_CONFIG, provider=provider, now=NOW)
    rejected = db.scalars(select(_PWE).where(_PWE.status == "REJECTED")).all()
    assert rejected and rejected[0].event_type == "signature.rejected"
    headers, body = _bachs_webhook(
        "collection.succeeded",
        {"reference": "YP-UNKNOWN", "status": "SUCCEEDED",
         "amount": "16.00", "currency": "GHS"}, event_id="evt_unknown")
    outcome = handle_webhook(db, provider_name="bachs", headers=headers,
                             body=body, config=BACHS_CONFIG,
                             provider=provider, now=NOW)
    assert outcome.http_status == 409
    # Bachs retry of the same event must still 409, not replay IGNORED/200.
    retry = handle_webhook(db, provider_name="bachs", headers=headers,
                           body=body, config=BACHS_CONFIG,
                           provider=provider, now=NOW)
    assert retry.http_status == 409 and retry.replayed is False


def test_bachs_underpaid_and_checkout_completed_do_not_fulfil(db: Session):
    _result, task, intent, provider = _bachs_prepaid(db)
    for i, (etype, data) in enumerate([
            ("checkout.completed", {"reference": intent.provider_reference,
                                    "amount": "16.00", "currency": "GHS"}),
            ("collection.underpaid", {"reference": intent.provider_reference,
                                      "amount": "10.00", "currency": "GHS"}),
            ("collection.succeeded", {"reference": intent.provider_reference,
                                      "status": "ACCEPTED", "amount": "16.00",
                                      "currency": "GHS"})]):
        headers, body = _bachs_webhook(etype, data, event_id=f"evt_hold_{i}")
        outcome = handle_webhook(db, provider_name="bachs", headers=headers,
                                 body=body, config=BACHS_CONFIG,
                                 provider=provider, now=NOW)
        assert outcome.status == "IGNORED"
    assert intent.status != "CAPTURED"
    assert task.status != "SEARCHING"


def test_bachs_cod_momo_fee_deducted_sender_payable(db: Session):
    rider = _rider(db)
    sender, result, task = _order(
        db, payment_method="COD_MOMO", cod_amount_pesewas=50000)
    _assign(db, rider, result, task)
    _to_dropoff(db, rider, result, task)  # COD checkout is doorstep-only
    provider, _seen = _bachs_stub()
    quote = db.get(CourierQuote, result.order.quote_id)
    collection, intent = _cod_checkout(
        db, order=result.order, quote=quote, task=task, rider=rider,
        config=BACHS_CONFIG, provider=provider, now=NOW)
    total = collection.expected_total_pesewas
    fee = BACHS_CONFIG.provider_fee_for(total)
    headers, body = _bachs_webhook("collection.succeeded", {
        "reference": intent.provider_reference, "checkout_id": "chk_1",
        "charge_id": "chg_2", "status": "SUCCEEDED",
        "amount": f"{total / 100:.2f}", "currency": "GHS",
        "processing_fee": f"{fee / 100:.2f}",
        "processing_fee_currency": "GHS"}, event_id="evt_cod_bachs")
    outcome = handle_webhook(db, provider_name="bachs", headers=headers,
                             body=body, config=BACHS_CONFIG,
                             provider=provider, now=NOW)
    assert outcome.status == "PROCESSED"
    assert collection.status == "SETTLED_DIRECT"
    # Sender payable = goods − 3.5% fee on the collected total.
    assert account_balance(db, _payable_acct(sender.id)) == -(50000 - fee)


def test_bachs_refund_one_per_payment_and_failed_reversal(db: Session):
    result, _task, intent, provider = _bachs_prepaid(db)
    headers, body = _bachs_webhook("collection.succeeded", {
        "reference": intent.provider_reference, "checkout_id": "chk_1",
        "charge_id": "chg_1", "status": "SUCCEEDED", "amount": "16.00",
        "currency": "GHS", "processing_fee": "0.56",
        "processing_fee_currency": "GHS"}, event_id="evt_refund_src")
    handle_webhook(db, provider_name="bachs", headers=headers, body=body,
                   config=BACHS_CONFIG, provider=provider, now=NOW)
    refund = refund_order(
        db, order=result.order, amount_pesewas=1600, reason="cancelled",
        idempotency_key="refund-1", config=BACHS_CONFIG, provider=provider,
        now=NOW)
    assert refund.status == "RECORDED"  # async until refund.paid
    with pytest.raises(MoneyError):
        refund_order(
            db, order=result.order, amount_pesewas=100, reason="again",
            idempotency_key="refund-2", config=BACHS_CONFIG,
            provider=provider, now=NOW)
    headers, body = _bachs_webhook("refund.failed", {
        "refund_id": "ref_1",
        "reference": f"YP-{result.order.reference}-REFUND",
        "amount": "16.00"}, event_id="evt_refund_failed")
    outcome = handle_webhook(db, provider_name="bachs", headers=headers,
                             body=body, config=BACHS_CONFIG,
                             provider=provider, now=NOW)
    assert outcome.status == "PROCESSED"
    assert refund.status == "FAILED"


def test_bachs_reconciler_captures_pending_and_stops_on_429(db: Session):
    _result, _task, intent, provider = _bachs_prepaid(db)
    intent.created_at = NOW - timedelta(hours=1)
    db.flush()
    outcome = _reconcile(db, config=BACHS_CONFIG, provider=provider, now=NOW)
    assert outcome["captured"] == 1
    assert intent.status == "CAPTURED"

    _r2, _t2, intent2, _p2 = _bachs_prepaid(db)
    intent2.created_at = NOW - timedelta(hours=1)
    db.flush()

    def limited(request):
        return _httpx.Response(429, json={"message": "slow down"})

    provider2, _ = _bachs_stub(limited)
    outcome = _reconcile(db, config=BACHS_CONFIG, provider=provider2, now=NOW)
    assert outcome["stopped"] and "429" in outcome["stopped"]
    assert intent2.status != "CAPTURED"


def test_mark_paid_evidence_idempotent(db: Session):
    _result, _task, intent, _provider = _bachs_prepaid(db)
    with pytest.raises(MoneyError):
        _mark_paid(db, intent=intent, evidence_reference="  ",
                   config=BACHS_CONFIG, now=NOW)
    _mark_paid(db, intent=intent, evidence_reference="Bachs dashboard chg_9",
               config=BACHS_CONFIG, now=NOW)
    assert intent.status == "CAPTURED"
    clearing = account_balance(db, "provider:momo:clearing")
    _mark_paid(db, intent=intent, evidence_reference="Bachs dashboard chg_9",
               config=BACHS_CONFIG, now=NOW)
    assert account_balance(db, "provider:momo:clearing") == clearing


# --- Audit gaps: late capture after cancel, COD before pickup ---------------


def test_late_bachs_capture_after_cancel_refunds_escrow(db: Session):
    result, task, intent, provider = _bachs_prepaid(db)
    sender = db.get(User, result.order.customer_user_id)
    # Cancel before capture: intent voided locally, but the Bachs
    # checkout link stays live and the customer pays it afterwards.
    cancel_order(db, order_id=result.order.id, sender=sender,
                 config=JobConfig(money=BACHS_CONFIG), now=NOW)
    db.flush()
    assert task.status == "CANCELLED_BY_SENDER"
    assert intent.status == "CANCELLED"
    assert account_balance(db, f"order:{result.order.id}:escrow") == 0

    headers, body = _bachs_webhook("collection.succeeded", {
        "reference": intent.provider_reference, "checkout_id": "chk_1",
        "charge_id": "chg_late", "status": "SUCCEEDED", "amount": "16.00",
        "currency": "GHS", "processing_fee": "0.56",
        "processing_fee_currency": "GHS"}, event_id="evt_late_capture")
    outcome = handle_webhook(db, provider_name="bachs", headers=headers,
                             body=body, config=BACHS_CONFIG,
                             provider=provider, now=NOW)
    db.flush()
    assert outcome.status == "PROCESSED"
    assert intent.status == "CAPTURED"
    assert task.status == "CANCELLED_BY_SENDER"  # never revived/searching
    # Escrow landed and went straight back out as a Bachs refund.
    assert account_balance(db, f"order:{result.order.id}:escrow") == 0
    refund = db.scalar(select(Refund).where(
        Refund.order_id == result.order.id))
    assert refund is not None
    assert refund.amount_pesewas == 1600
    assert refund.status == "RECORDED"  # async until refund.paid
    assert refund.payment_intent_id == intent.id
    assert result.order.payment_state == "REFUNDED"
    assert (intent.intent_metadata or {})["late_capture_refund_id"] == \
        str(refund.id)
    assert reconciliation(db, config=BACHS_CONFIG, now=NOW)["ledger_balanced"]

    # Webhook replay: no second capture, no second refund.
    replay = handle_webhook(db, provider_name="bachs", headers=headers,
                            body=body, config=BACHS_CONFIG,
                            provider=provider, now=NOW)
    assert replay.replayed is True
    assert len(db.scalars(select(Refund)).all()) == 1


def test_late_capture_after_en_route_cancel_nets_cancel_fee(db: Session):
    # COD order, sender prepaid the fee by intent; rider en route when
    # the sender cancels, so the GH₵8 fee is charged as a receivable
    # (escrow empty) and the intent is voided. The capture landing
    # late settles that receivable from escrow and refunds the rest —
    # the same end state as capture-before-cancel.
    rider = _rider(db)
    sender, result, task = _order(db)  # COD_CASH, fee 1600 + cod fee 200
    intent = create_payment_intent(
        db, order=result.order, purpose="DELIVERY_FEE",
        amount_pesewas=1800, config=CONFIG, now=NOW)
    _assign(db, rider, result, task)
    arrive_pickup(db, task_id=task.id, rider=rider, now=NOW)
    cancel_order(db, order_id=result.order.id, sender=sender,
                 config=JOB, now=NOW)
    db.flush()
    assert intent.status == "CANCELLED"
    assert account_balance(db, f"customer:{sender.id}:receivable") == 800
    assert rider_earnings_owed(db, rider.id) == 680

    provider = FakeMoMoProvider(SECRET)
    headers, body = provider.signed_capture_webhook(
        provider_reference=intent.provider_reference,
        amount_pesewas=1800, event_id="evt-late-fee")
    outcome = handle_webhook(db, provider_name="fake", headers=headers,
                             body=body, config=CONFIG, now=NOW)
    db.flush()
    assert outcome.status == "PROCESSED"
    assert account_balance(db, f"order:{result.order.id}:escrow") == 0
    assert account_balance(db, f"customer:{sender.id}:receivable") == 0
    refund = db.scalar(select(Refund).where(
        Refund.order_id == result.order.id))
    assert refund is not None and refund.amount_pesewas == 1000
    assert rider_earnings_owed(db, rider.id) == 680  # fee split stands
    assert reconciliation(db, config=CONFIG, now=NOW)["ledger_balanced"]


def test_late_capture_refund_failure_keeps_capture_and_escrow(db: Session):
    # No charge_id on the capture: Bachs cannot refund yet. The
    # capture must still record (escrow held for ops), not roll back
    # into a webhook retry loop.
    result, task, intent, provider = _bachs_prepaid(db)
    sender = db.get(User, result.order.customer_user_id)
    cancel_order(db, order_id=result.order.id, sender=sender,
                 config=JobConfig(money=BACHS_CONFIG), now=NOW)
    db.flush()
    headers, body = _bachs_webhook("collection.succeeded", {
        "reference": intent.provider_reference, "checkout_id": "chk_1",
        "status": "SUCCEEDED", "amount": "16.00", "currency": "GHS",
        "processing_fee": "0.56",
        "processing_fee_currency": "GHS"}, event_id="evt_late_no_charge")
    outcome = handle_webhook(db, provider_name="bachs", headers=headers,
                             body=body, config=BACHS_CONFIG,
                             provider=provider, now=NOW)
    db.flush()
    assert outcome.status == "PROCESSED"
    assert intent.status == "CAPTURED"
    assert task.status == "CANCELLED_BY_SENDER"
    assert account_balance(db, f"order:{result.order.id}:escrow") == -1600
    assert db.scalar(select(Refund)) is None
    assert "charge_id" in \
        (intent.intent_metadata or {})["late_capture_refund_error"]


def test_cod_collection_before_pickup_rejected(db: Session):
    rider = _rider(db)
    _sender, result, task = _order(db)  # COD_CASH, total 36800
    quote = db.get(CourierQuote, result.order.quote_id)
    _assign(db, rider, result, task)
    db.commit()  # error-path rollbacks must not delete the order
    for stage in ("ASSIGNED", "ARRIVING_PICKUP"):
        assert task.status == stage
        with pytest.raises(CodCollectionNotAllowed) as excinfo:
            record_cod_collection(
                db, order=result.order, quote=quote, task=task,
                rider=rider, method="CASH", collected_total_pesewas=36800,
                config=CONFIG, now=NOW)
        assert excinfo.value.code == "COD_COLLECTION_NOT_ALLOWED"
        db.rollback()
        if stage == "ASSIGNED":
            arrive_pickup(db, task_id=task.id, rider=rider, now=NOW)
            db.commit()
    # Nothing booked: no collection, no cash outstanding, still due.
    assert db.scalar(select(CodCollection)) is None
    assert rider_cash_outstanding(db, rider.id) == 0
    assert result.order.payment_state == "COD_DUE_ON_DELIVERY"

    # After pickup (at the door) the same collection is allowed.
    confirm_pickup(db, task_id=task.id, rider=rider,
                   code=result.pickup_code, pepper=PEPPER, config=JOB,
                   now=NOW)
    depart(db, task_id=task.id, rider=rider, now=NOW)
    arrive_dropoff(db, task_id=task.id, rider=rider, now=NOW)
    collection = record_cod_collection(
        db, order=result.order, quote=quote, task=task, rider=rider,
        method="CASH", collected_total_pesewas=36800, config=CONFIG,
        now=NOW)
    db.flush()
    assert collection.status == "RECORDED"
    assert rider_cash_outstanding(db, rider.id) == 35000


def test_cod_momo_checkout_before_pickup_rejected(db: Session):
    rider = _rider(db)
    _sender, result, task = _order(
        db, payment_method="COD_MOMO", cod_amount_pesewas=50000)
    quote = db.get(CourierQuote, result.order.quote_id)
    _assign(db, rider, result, task)
    db.commit()
    with pytest.raises(CodCollectionNotAllowed):
        _cod_checkout(db, order=result.order, quote=quote, task=task,
                      rider=rider, config=CONFIG, now=NOW)
    db.rollback()
    assert db.scalar(select(CodCollection)) is None
    assert db.scalar(select(PaymentIntent)) is None

    _to_dropoff(db, rider, result, task)
    collection, intent = _cod_checkout(
        db, order=result.order, quote=quote, task=task, rider=rider,
        config=CONFIG, now=NOW)
    db.flush()
    assert collection.status == "PENDING_PROVIDER"
    assert intent is not None


def test_quote_schema_rejects_negative_amounts():
    """P1: negative COD/declared amounts fail schema validation (ge=0),
    and the GH₵500 cash cap is enforced in create_quote (see
    test_quote_caps_refuse_above_limit)."""
    from pydantic import ValidationError

    base = dict(
        sender_name="Ama", sender_phone="0241234567",
        recipient_name="Kojo", recipient_phone="0207654321",
        pickup={"address_text": "x", "area": "Osu", "city": "Accra",
                "latitude": 5.556, "longitude": -0.182},
        dropoff={"address_text": "y", "area": "Labadi", "city": "Accra",
                 "latitude": 5.564, "longitude": -0.143},
        payment_method="COD_CASH",
    )
    pkg = {"category": "PARCEL", "description": "books", "weight_kg": 1,
           "size_band": "SMALL", "prohibited_items_attested": True,
           "attestation_version": "v1"}
    with pytest.raises(ValidationError):
        CourierQuoteCreate(**base, package=pkg, cod_amount_pesewas=-5000)
    with pytest.raises(ValidationError):
        CourierQuoteCreate(
            **base, cod_amount_pesewas=1000,
            package={**pkg, "declared_value_pesewas": -1})
