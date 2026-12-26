"""Money service: ledger, payments, COD, fees, refunds, payouts.

Slice 7 (design §5). Callers own the transaction: flush, never commit,
matching the other modules. Every money movement is idempotent — the
ledger transaction, payment intent, COD collection, remittance, fee
charge, refund and payout batch each carry a unique idempotency key,
and replaying a movement returns the recorded result without posting
again. Webhook replays therefore never double-credit.

D4/D6/D9 settled 2026-12-23 (recommended package): values come from
``MoneyConfig`` as env-overridable config defaults.
"""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.courier.pricing import (
    PricingConfig,
    compute_return_fare_pesewas,
    compute_rider_earnings_pesewas,
    compute_wait_fee_pesewas,
)
from app.modules.deliveries.models import DeliveryTask
from app.modules.deliveries.service import transition
from app.modules.deliveries.state_machine import ActorType, DeliveryStatus
from app.modules.identity.models import User
from app.modules.money.config import MoneyConfig
from app.modules.money.models import (
    CodCollection,
    CodRemittance,
    CodRemittanceAllocation,
    FeeCharge,
    LedgerEntry,
    LedgerTransaction,
    PaymentIntent,
    PaymentWebhookEvent,
    PayoutBatch,
    PayoutItem,
    Refund,
)
from app.modules.money.providers import (
    PaymentProvider,
    ProviderError,
    WebhookEvent,
    WebhookVerificationError,
    get_provider,
)
from app.modules.riders.models import RiderProfile

# Ledger account keys (see models.py for the chart of accounts).
PROVIDER_CLEARING = "provider:momo:clearing"
PLATFORM_DELIVERY_REVENUE = "platform:revenue:delivery"
PLATFORM_COD_FEE_REVENUE = "platform:revenue:cod_fee"
PLATFORM_FEE_REVENUE = "platform:revenue:fees"
PLATFORM_CLAIMS_RESERVE = "platform:claims_reserve"
PLATFORM_PROVIDER_FEE_EXPENSE = "platform:expense:provider_fees"


def order_escrow_account(order_id: UUID) -> str:
    return f"order:{order_id}:escrow"


def rider_cash_account(rider_id: UUID) -> str:
    return f"rider:{rider_id}:cash"


def rider_fee_cash_account(rider_id: UUID) -> str:
    return f"rider:{rider_id}:fee_cash"


def rider_earnings_account(rider_id: UUID) -> str:
    return f"rider:{rider_id}:earnings"


def sender_cod_payable_account(user_id: UUID) -> str:
    return f"sender:{user_id}:cod_payable"


def customer_receivable_account(user_id: UUID) -> str:
    return f"customer:{user_id}:receivable"


class MoneyError(Exception):
    code = "MONEY_ERROR"
    status_code = 422


class OrderNotFound(MoneyError):
    code = "ORDER_NOT_FOUND"
    status_code = 404


class PrepaidNotCaptured(MoneyError):
    """Prepaid orders must not enter SEARCHING before capture."""

    code = "PREPAID_NOT_CAPTURED"
    status_code = 409


class CodLimitExceeded(MoneyError):
    code = "COD_LIMIT_EXCEEDED"
    status_code = 422


class CodCollectionRequired(MoneyError):
    code = "COD_COLLECTION_REQUIRED"
    status_code = 409


class CodAmountMismatch(MoneyError):
    code = "COD_AMOUNT_MISMATCH"
    status_code = 422


class CodAlreadyCollected(MoneyError):
    code = "COD_ALREADY_COLLECTED"
    status_code = 409


class CodCollectionNotAllowed(MoneyError):
    """COD is collected at the door, after pickup — never before."""

    code = "COD_COLLECTION_NOT_ALLOWED"
    status_code = 409


class OverRemittance(MoneyError):
    code = "OVER_REMITTANCE"
    status_code = 422


class RefundExceedsCaptured(MoneyError):
    code = "REFUND_EXCEEDS_CAPTURED"
    status_code = 422


class LedgerUnbalanced(MoneyError):
    code = "LEDGER_UNBALANCED"
    status_code = 500


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:  # SQLite drops tzinfo
        return value.replace(tzinfo=UTC)
    return value


def provider_for(config: MoneyConfig) -> PaymentProvider:
    if config.payment_provider == "bachs":
        return get_provider(
            "bachs", config.bachs_webhook_secret,
            api_key=config.bachs_api_key,
            webhook_secret_prev=config.bachs_webhook_secret_prev,
            base_url=config.bachs_base_url, enabled=config.bachs_enabled,
            success_url=config.bachs_success_url,
            cancel_url=config.bachs_cancel_url,
            timeout_seconds=config.bachs_timeout_seconds,
        )
    return get_provider(config.payment_provider, config.payment_webhook_secret)


def payment_availability(config: MoneyConfig) -> dict:
    bachs_live = config.payment_provider == "bachs" and config.bachs_enabled
    return {
        "provider": config.payment_provider,
        "bachs_enabled": bachs_live,
        # MoMo is only offered when Bachs is actually live; the fake
        # provider must never advertise it to customers (smoke 2026-12-24).
        "momo_available": bachs_live,
        "cod_cash_available": True,
        "bachs_fee_bps": config.bachs_fee_bps,
    }


# --- Ledger ---------------------------------------------------------------

# One entry line: (account_key, debit_pesewas, credit_pesewas).
EntryLine = tuple[str, int, int]


def post_ledger(
    db: Session,
    *,
    kind: str,
    idempotency_key: str,
    entries: list[EntryLine],
    order_id: UUID | None = None,
    task_id: UUID | None = None,
    rider_id: UUID | None = None,
    memo: str | None = None,
    metadata: dict | None = None,
    now: datetime | None = None,
) -> tuple[LedgerTransaction, bool]:
    """Post one balanced transaction
    replay returns the recorded one.

    Zero lines are dropped
    a movement with no positive lines posts
    nothing and returns (None-like sentinel transaction, True) via a
    zero-entry transaction only when the caller needs a row — callers
    here always pass at least one positive pair.
    """
    existing = db.scalar(
        select(LedgerTransaction).where(
            LedgerTransaction.idempotency_key == idempotency_key
        )
    )
    if existing is not None:
        return existing, True
    lines = [(a, d, c) for a, d, c in entries if d > 0 or c > 0]
    total_debit = sum(d for _, d, _ in lines)
    total_credit = sum(c for _, _, c in lines)
    if not lines or total_debit != total_credit or total_debit <= 0:
        raise LedgerUnbalanced(
            f"Ledger transaction {kind} does not balance: "
            f"debits {total_debit} != credits {total_credit}"
        )
    for account, debit, credit in lines:
        if debit < 0 or credit < 0 or (debit > 0 and credit > 0):
            raise LedgerUnbalanced(f"Invalid ledger line for {account}")
    now = now or datetime.now(UTC)
    transaction = LedgerTransaction(
        id=uuid4(),
        kind=kind,
        idempotency_key=idempotency_key,
        order_id=order_id,
        task_id=task_id,
        rider_id=rider_id,
        currency="GHS",
        memo=memo,
        transaction_metadata=metadata,
        created_at=now,
    )
    db.add(transaction)
    db.flush()
    for account, debit, credit in lines:
        db.add(
            LedgerEntry(
                id=uuid4(),
                transaction_id=transaction.id,
                account_key=account,
                debit_pesewas=debit,
                credit_pesewas=credit,
                created_at=now,
            )
        )
    db.flush()
    return transaction, False


def account_balance(db: Session, account_key: str) -> int:
    """Debit-minus-credit balance derived from entries (never stored)."""
    debit, credit = db.execute(
        select(
            func.coalesce(func.sum(LedgerEntry.debit_pesewas), 0),
            func.coalesce(func.sum(LedgerEntry.credit_pesewas), 0),
        ).where(LedgerEntry.account_key == account_key)
    ).one()
    return int(debit) - int(credit)


def rider_earnings_owed(db: Session, rider_id: UUID) -> int:
    """Earnings payable to the rider (liability: credit balance)."""
    return -account_balance(db, rider_earnings_account(rider_id))


def _pricing_from_snapshot(quote: CourierQuote) -> PricingConfig:
    snap = quote.pricing_snapshot or {}
    defaults = PricingConfig(
        version="aggressive-v1",
        base_fare_pesewas=1000,
        per_km_pesewas=200,
        minimum_fare_pesewas=1600,
        cancel_fee_en_route_pesewas=800,
        wait_free_minutes=5,
        wait_per_minute_pesewas=40,
        wait_cap_pesewas=800,
        rider_share_percent=85,
        rider_minimum_pesewas=1400,
        road_factor=1.3,
        quote_ttl_seconds=600,
    )
    values = {**defaults.__dict__}
    for key in values:
        if key in snap:
            values[key] = snap[key]
    return PricingConfig(**values)


def _claims_levy_lines(
    config: MoneyConfig, platform_share_pesewas: int
) -> list[EntryLine]:
    """decision D4 (settled 2026-12-23): GH₵0.50/order reserve levy from platform take."""
    levy = min(config.claims_reserve_per_order_pesewas, platform_share_pesewas)
    if levy <= 0:
        return []
    return [
        (PLATFORM_DELIVERY_REVENUE, levy, 0),
        (PLATFORM_CLAIMS_RESERVE, 0, levy),
    ]


def _fee_split_lines(
    *,
    order: CourierOrder,
    quote: CourierQuote,
    rider_id: UUID,
    config: MoneyConfig,
    include_cod_fee: bool,
) -> list[EntryLine]:
    """Credits for the delivery fee (+ cash-COD fee when recipient-pays).

    Rider share is the quote's snapshotted estimate (85%, min GH₵14);
    the platform keeps the remainder. COD fee split is decision D9 (settled 2026-12-23).
    """
    fee = order.delivery_fee_pesewas
    rider_share = quote.rider_earnings_estimate_pesewas
    lines: list[EntryLine] = [
        (rider_earnings_account(rider_id), 0, rider_share),
        (PLATFORM_DELIVERY_REVENUE, 0, fee - rider_share),
    ]
    if include_cod_fee and order.cod_fee_pesewas > 0:
        rider_cod = min(
            config.cod_fee_rider_share_pesewas, order.cod_fee_pesewas
        )
        lines.append((rider_earnings_account(rider_id), 0, rider_cod))
        lines.append(
            (PLATFORM_COD_FEE_REVENUE, 0, order.cod_fee_pesewas - rider_cod)
        )
    lines.extend(_claims_levy_lines(config, fee - rider_share))
    return lines


# --- Payment intents + webhooks ------------------------------------------


def create_payment_intent(
    db: Session,
    *,
    order: CourierOrder,
    purpose: str,
    amount_pesewas: int,
    payer_phone_e164: str | None = None,
    idempotency_key: str | None = None,
    config: MoneyConfig,
    provider: PaymentProvider | None = None,
    now: datetime | None = None,
) -> PaymentIntent:
    """Create (or replay) a provider payment intent for an order."""
    now = now or datetime.now(UTC)
    if amount_pesewas <= 0:
        raise MoneyError("Payment amount must be positive")
    key = idempotency_key or f"intent:{order.id}:{purpose}"
    existing = db.scalar(
        select(PaymentIntent).where(PaymentIntent.idempotency_key == key)
    )
    if existing is not None and existing.status not in (
        "FAILED",
        "EXPIRED",
        "CANCELLED",
    ):
        return existing
    if existing is not None:
        # A dead intent under the same key: mint a fresh attempt key so
        # the payer can retry without breaking idempotency of the old.
        attempts = db.scalar(
            select(func.count(PaymentIntent.id)).where(
                PaymentIntent.order_id == order.id,
                PaymentIntent.purpose == purpose,
            )
        )
        key = f"{key}:retry{attempts}"
    provider = provider or provider_for(config)
    attempts = db.scalar(
        select(func.count(PaymentIntent.id)).where(
            PaymentIntent.order_id == order.id,
            PaymentIntent.purpose == purpose,
        )
    ) or 0
    purpose_code = {
        "PREPAID_DELIVERY_FEE": "PRE", "DELIVERY_FEE": "FEE",
        "COD_COLLECTION": "COD", "FEE": "FEE",
    }.get(purpose, "PAY")
    reference = f"YP-{order.reference}-{purpose_code}-{attempts + 1}"[:128]
    created = provider.create_intent(
        amount_pesewas=amount_pesewas,
        currency=order.currency,
        purpose=purpose,
        order_reference=order.reference,
        payer_phone_e164=payer_phone_e164,
        reference=reference,
        expires_in_minutes=max(1, config.payment_intent_ttl_seconds // 60),
        metadata={"payment_intent_key": key},
    )
    intent = PaymentIntent(
        id=uuid4(),
        order_id=order.id,
        purpose=purpose,
        amount_pesewas=amount_pesewas,
        currency=order.currency,
        provider=provider.name,
        provider_reference=created.provider_reference,
        status=created.status,
        payer_phone_e164=payer_phone_e164,
        idempotency_key=key,
        intent_metadata={
            "instructions": created.instructions,
            "reference": reference,
            "checkout_id": created.checkout_id,
            "checkout_url": created.checkout_url,
            "charge_id": created.charge_id,
            "estimated_fee_pesewas": config.provider_fee_for(amount_pesewas),
            "fee_bps": config.bachs_fee_bps if provider.name == "bachs" else 0,
        },
        expires_at=now + timedelta(seconds=config.payment_intent_ttl_seconds),
        created_at=now,
        updated_at=now,
    )
    db.add(intent)
    db.flush()
    return intent


def prepaid_intent_for_order(
    db: Session,
    *,
    order: CourierOrder,
    payer_phone_e164: str | None = None,
    idempotency_key: str | None = None,
    config: MoneyConfig,
    provider: PaymentProvider | None = None,
    now: datetime | None = None,
) -> PaymentIntent:
    """Intent for the prepaid delivery fee (sender pays before search).

    Slice 8: a bought declared-value protection fee (decision D4 (settled 2026-12-23))
    is sender-paid at booking, so it rides on the same prepaid intent
    into escrow and is earned into the claims reserve at settlement;
    a pre-pickup cancel/no-rider refund returns it with the fee.
    """
    if order.payment_method != "MOMO_PREPAID":
        raise MoneyError("Only MOMO_PREPAID orders take a prepaid intent")
    if order.payment_state == "PAID":
        raise MoneyError("Order is already paid")
    return create_payment_intent(
        db,
        order=order,
        purpose="PREPAID_DELIVERY_FEE",
        amount_pesewas=order.delivery_fee_pesewas + order.protection_fee_pesewas,
        payer_phone_e164=payer_phone_e164,
        idempotency_key=idempotency_key,
        config=config,
        provider=provider,
        now=now,
    )


@dataclass
class WebhookResult:
    status: str  # PROCESSED | IGNORED | REJECTED
    replayed: bool
    intent: PaymentIntent | None = None
    detail: str = ""
    http_status: int = 200


def _record_webhook_event(
    db: Session, *, provider_name: str, event_id: str, event_type: str,
    intent: PaymentIntent | None, status: str, payload: dict | None,
    now: datetime,
) -> PaymentWebhookEvent:
    existing = db.scalar(select(PaymentWebhookEvent).where(
        PaymentWebhookEvent.provider == provider_name,
        PaymentWebhookEvent.provider_event_id == event_id))
    if existing is not None:
        return existing
    row = PaymentWebhookEvent(
        id=uuid4(), provider=provider_name, provider_event_id=event_id,
        event_type=event_type,
        payment_intent_id=intent.id if intent else None,
        status=status, payload=payload, processed_at=now, created_at=now)
    db.add(row)
    db.flush()
    return row


def _capture_intent(
    db: Session, *, intent: PaymentIntent, config: MoneyConfig,
    now: datetime, fee_pesewas: int | None = None,
    charge_id: str | None = None, source: str = "webhook",
    provider: PaymentProvider | None = None,
) -> bool:
    if intent.status == "CAPTURED":
        return False
    metadata = dict(intent.intent_metadata or {})
    fee = fee_pesewas
    if fee is None:
        fee = metadata.get("estimated_fee_pesewas")
    if fee is None:
        fee = config.provider_fee_for(intent.amount_pesewas)
    fee = max(0, min(int(fee), intent.amount_pesewas))
    metadata.update({
        "actual_fee_pesewas": fee,
        "net_pesewas": intent.amount_pesewas - fee,
        "capture_source": source,
    })
    if charge_id:
        metadata["charge_id"] = charge_id
    intent.intent_metadata = metadata
    intent.status = "CAPTURED"
    intent.captured_at = now
    intent.updated_at = now
    order = db.get(CourierOrder, intent.order_id)
    _apply_capture(
        db, order=order, intent=intent, config=config, now=now,
        provider=provider,
    )
    db.flush()
    return True


def _apply_refund_event(
    db: Session, *, event: WebhookEvent, now: datetime
) -> WebhookResult:
    refund = db.scalar(select(Refund).where(
        Refund.provider_reference == event.refund_id)) if event.refund_id else None
    if refund is None and event.refund_reference:
        # Our refund reference is embedded in the idempotency key.
        refund = db.scalar(select(Refund).where(
            Refund.idempotency_key.like(f"%{event.refund_reference}%")))
    if refund is None:
        return WebhookResult("IGNORED", False, None,
                             "Unknown refund", http_status=409)
    if event.event_type == "refund.paid":
        refund.status = "PROCESSED"
    elif event.event_type == "refund.failed" and refund.status != "FAILED":
        refund.status = "FAILED"
        order = db.get(CourierOrder, refund.order_id)
        # Reverse the creation posting; original Bachs fee stays expensed.
        post_ledger(
            db, kind="REFUND_FAILED_REVERSAL",
            idempotency_key=f"refund-failed:{refund.id}",
            entries=[(PROVIDER_CLEARING, refund.amount_pesewas, 0),
                     (order_escrow_account(refund.order_id), 0,
                      refund.amount_pesewas)],
            order_id=refund.order_id,
            memo=f"Refund failed and reversed for {order.reference if order else refund.order_id}",
            now=now)
        if order is not None and order.payment_state == "REFUNDED":
            order.payment_state = "PAID"
            order.updated_at = now
    refund.updated_at = now
    db.flush()
    intent = db.get(PaymentIntent, refund.payment_intent_id) \
        if refund.payment_intent_id else None
    return WebhookResult("PROCESSED", False, intent, "Refund event applied")


def handle_webhook(
    db: Session, *, provider_name: str, headers: dict, body: bytes,
    config: MoneyConfig, provider: PaymentProvider | None = None,
    now: datetime | None = None,
) -> WebhookResult:
    """Verify + apply a provider webhook exactly once.

    Only signed collection.succeeded (mapped payment.captured) fulfils.
    Every delivery, including signature failures, is audit-logged.
    Unknown references return 409 so Bachs retries
    amount mismatches
    and already-captured intents are 2xx business-final outcomes.
    """
    now = now or datetime.now(UTC)
    provider = provider or provider_for(config)
    if provider_name != provider.name:
        raise MoneyError(f"Unknown payment provider '{provider_name}'")
    try:
        event = provider.verify_webhook(headers=headers, body=body)
    except WebhookVerificationError as exc:
        digest = hashlib.sha256(body).hexdigest()[:40]
        _record_webhook_event(
            db, provider_name=provider.name,
            event_id=f"rejected:{digest}", event_type="signature.rejected",
            intent=None, status="REJECTED",
            payload={"signature_valid": False, "error": str(exc),
                     "body_sha256": hashlib.sha256(body).hexdigest()},
            now=now)
        db.flush()
        raise
    recorded = db.scalar(select(PaymentWebhookEvent).where(
        PaymentWebhookEvent.provider == provider.name,
        PaymentWebhookEvent.provider_event_id == event.provider_event_id))
    if recorded is not None:
        intent = db.get(PaymentIntent, recorded.payment_intent_id) \
            if recorded.payment_intent_id else None
        return WebhookResult(recorded.status, True, intent,
                             "Webhook already processed; no money moved again")
    if event.event_type.startswith("refund."):
        result = _apply_refund_event(db, event=event, now=now)
        _record_webhook_event(
            db, provider_name=provider.name,
            event_id=(event.provider_event_id if result.http_status == 200
                      else f"{event.provider_event_id}:retry:{uuid4().hex[:12]}"),
            event_type=event.event_type,
            intent=result.intent, status=result.status,
            payload=event.raw, now=now)
        return result
    intent = db.scalar(select(PaymentIntent).where(
        PaymentIntent.provider_reference == event.provider_reference))
    if intent is None and event.checkout_id:
        # Fallback for a reference race / legacy payload.
        candidates = db.scalars(select(PaymentIntent).where(
            PaymentIntent.provider == provider.name)).all()
        intent = next((i for i in candidates
                       if (i.intent_metadata or {}).get("checkout_id")
                       == event.checkout_id), None)
    def record(status: str) -> None:
        _record_webhook_event(
            db, provider_name=provider.name,
            event_id=event.provider_event_id, event_type=event.event_type,
            intent=intent, status=status, payload=event.raw, now=now)
    if intent is None:
        # Audit each delivery under a unique id: recording the bare event
        # id would poison Bachs' retry (duplicate check would replay
        # IGNORED/200 and the payment could never fulfil).
        _record_webhook_event(
            db, provider_name=provider.name,
            event_id=f"{event.provider_event_id}:unknown:{uuid4().hex[:12]}",
            event_type=event.event_type, intent=None, status="IGNORED",
            payload=event.raw, now=now)
        return WebhookResult("IGNORED", False, None,
                             "Unknown payment reference; retry",
                             http_status=409)
    if event.event_type in {"checkout.completed", "payment.underpaid"}:
        record("IGNORED")
        return WebhookResult("IGNORED", False, intent,
                             "Not a fulfilment event; held for ops/reconciler")
    if event.amount_pesewas != intent.amount_pesewas or event.currency != intent.currency:
        record("REJECTED")
        return WebhookResult("REJECTED", False, intent,
                             "Webhook amount does not match intent")
    if event.event_type in {"payment.failed", "payment.expired"}:
        if intent.status != "CAPTURED":
            intent.status = "FAILED" if event.event_type == "payment.failed" else "EXPIRED"
            intent.updated_at = now
        record("PROCESSED")
        db.flush()
        return WebhookResult("PROCESSED", False, intent, "Payment not captured")
    if event.event_type != "payment.captured":
        record("IGNORED")
        return WebhookResult("IGNORED", False, intent, "Unhandled event type")
    if intent.status == "CAPTURED":
        record("IGNORED")
        return WebhookResult("IGNORED", False, intent,
                             "Intent already captured; not re-credited")
    _capture_intent(db, intent=intent, config=config, now=now,
                    fee_pesewas=event.fee_pesewas,
                    charge_id=event.charge_id, source="webhook",
                    provider=provider)
    record("PROCESSED")
    db.flush()
    return WebhookResult("PROCESSED", False, intent, "Payment captured")

# Task states where the delivery will never happen, so an escrow
# capture landing now (e.g. the customer paid the Bachs checkout link
# after cancelling — voiding the intent is local, the link stays live)
# must go straight back out as a refund instead of stranding in escrow.
_LATE_CAPTURE_REFUND_STATUSES = frozenset({
    DeliveryStatus.CANCELLED_BY_SENDER.value,
    DeliveryStatus.CANCELLED_BY_RIDER.value,
    DeliveryStatus.CANCELLED_BY_SYSTEM.value,
    DeliveryStatus.EXPIRED_NO_RIDER.value,
})


def _apply_capture(
    db: Session,
    *,
    order: CourierOrder,
    intent: PaymentIntent,
    config: MoneyConfig,
    now: datetime,
    provider: PaymentProvider | None = None,
) -> None:
    """Ledger + state effects of a captured intent, by purpose."""
    task = db.get(DeliveryTask, order.delivery_task_id)
    if intent.purpose == "COD_COLLECTION":
        collection = db.scalar(
            select(CodCollection).where(
                CodCollection.payment_intent_id == intent.id
            )
        )
        if collection is not None:
            _settle_cod_momo_collection(
                db, order=order, task=task, collection=collection,
                config=config, now=now,
            )
        return

    # Prepaid / delivery-fee / fee intents land in order escrow until
    # the fee is earned (delivery) or refunded.
    fee = int((intent.intent_metadata or {}).get("actual_fee_pesewas", 0))
    post_ledger(
        db,
        kind="PAYMENT_CAPTURED",
        idempotency_key=f"capture:{intent.id}",
        entries=[
            (PROVIDER_CLEARING, intent.amount_pesewas - fee, 0),
            (PLATFORM_PROVIDER_FEE_EXPENSE, fee, 0),
            (order_escrow_account(order.id), 0, intent.amount_pesewas),
        ],
        order_id=order.id,
        task_id=task.id if task else None,
        memo=f"{intent.purpose} captured for {order.reference}",
        now=now,
    )
    if task is not None and task.status in _LATE_CAPTURE_REFUND_STATUSES:
        # Late capture after cancel/expiry: the order will never run,
        # so refund the escrow (net of any cancel fee already charged
        # as a receivable) instead of marking it PAID / searching.
        if intent.purpose == "PREPAID_DELIVERY_FEE":
            # So refund_order flips it to REFUNDED once escrow empties.
            order.payment_state = "PAID"
            order.updated_at = now
        _refund_late_capture(
            db, order=order, task=task, intent=intent, config=config,
            provider=provider, now=now,
        )
        db.flush()
        return
    if intent.purpose == "PREPAID_DELIVERY_FEE":
        order.payment_state = "PAID"
        order.updated_at = now
        # Prepaid-captured-before-searching guard: only now may the
        # task enter SEARCHING (confirm left it in DRAFT_QUOTE).
        if task is not None and task.status == DeliveryStatus.DRAFT_QUOTE.value:
            transition(
                db,
                task,
                DeliveryStatus.SEARCHING,
                actor_type=ActorType.SENDER,
                actor_user_id=order.customer_user_id,
                idempotency_key=f"prepaid-captured:{order.id}",
                metadata={"order_reference": order.reference},
                now=now,
            )
            order.status = task.status
    db.flush()


def _settle_cancel_fee_receivable_from_escrow(
    db: Session, *, order: CourierOrder, task: DeliveryTask,
    intent: PaymentIntent, now: datetime,
) -> None:
    """Net a cancel fee charged as a receivable against late escrow.

    At cancel time escrow was empty, so the en-route fee became a
    customer receivable. When the capture lands late, settling that
    receivable from escrow converges on the capture-before-cancel end
    state (fee kept, remainder refunded) instead of refunding in full
    and leaving the sender owing the fee separately.
    """
    charge = db.scalar(select(FeeCharge).where(
        FeeCharge.idempotency_key == f"cancel-fee:{order.id}"))
    if charge is None or charge.ledger_transaction_id is None:
        return
    receivable_account = customer_receivable_account(order.customer_user_id)
    charged = int(db.scalar(
        select(func.coalesce(func.sum(LedgerEntry.debit_pesewas), 0)).where(
            LedgerEntry.transaction_id == charge.ledger_transaction_id,
            LedgerEntry.account_key == receivable_account,
        )) or 0)
    settled = int(db.scalar(
        select(func.coalesce(func.sum(LedgerEntry.credit_pesewas), 0))
        .join(LedgerTransaction,
              LedgerEntry.transaction_id == LedgerTransaction.id)
        .where(
            LedgerTransaction.kind == "CANCEL_FEE_SETTLED_FROM_ESCROW",
            LedgerTransaction.order_id == order.id,
            LedgerEntry.account_key == receivable_account,
        )) or 0)
    escrow = -account_balance(db, order_escrow_account(order.id))
    amount = min(charged - settled, max(escrow, 0))
    if amount <= 0:
        return
    post_ledger(
        db,
        kind="CANCEL_FEE_SETTLED_FROM_ESCROW",
        idempotency_key=f"cancel-fee-escrow-settle:{charge.id}:{intent.id}",
        entries=[
            (order_escrow_account(order.id), amount, 0),
            (receivable_account, 0, amount),
        ],
        order_id=order.id,
        task_id=task.id,
        memo=f"Cancel fee settled from late capture for {order.reference}",
        now=now,
    )


def _refund_late_capture(
    db: Session, *, order: CourierOrder, task: DeliveryTask,
    intent: PaymentIntent, config: MoneyConfig,
    provider: PaymentProvider | None, now: datetime,
) -> None:
    """Refund escrow captured after the order already ended.

    A refund failure (e.g. Bachs needs a charge_id a manual mark-paid
    never recorded, or the provider API is down) must not roll back
    the capture itself: escrow stays held, the error is stamped on
    the intent for ops, and the admin refund path can finish it.
    """
    _settle_cancel_fee_receivable_from_escrow(
        db, order=order, task=task, intent=intent, now=now)
    metadata = dict(intent.intent_metadata or {})
    metadata["late_capture_task_status"] = task.status
    try:
        refund = auto_refund_escrow_remainder(
            db,
            order=order,
            reason=(
                "Payment captured after the order ended "
                f"({task.status}); escrow refunded"
            ),
            idempotency_key=f"late-capture-refund:{intent.id}",
            config=config,
            provider=provider,
            now=now,
        )
    except (MoneyError, ProviderError) as exc:
        metadata["late_capture_refund_error"] = str(exc)
        intent.intent_metadata = metadata
        db.flush()
        return
    metadata["late_capture_refund_id"] = str(refund.id) if refund else None
    intent.intent_metadata = metadata
    db.flush()


def assert_prepaid_captured(order: CourierOrder) -> None:
    """Guard: a prepaid order may not be dispatched before capture."""
    if order.payment_method == "MOMO_PREPAID" and order.payment_state != "PAID":
        raise PrepaidNotCaptured(
            "Prepaid order has not been captured; it cannot enter SEARCHING"
        )


# --- COD state: outstanding, caps, probation (decision D9 (settled 2026-12-23)) ----------


@dataclass
class RiderCodState:
    rider_id: UUID
    outstanding_pesewas: int
    cash_cap_pesewas: int
    max_per_order_pesewas: int
    on_probation: bool
    completed_deliveries: int
    overdue_pesewas: int

    @property
    def over_cap(self) -> bool:
        return self.outstanding_pesewas >= self.cash_cap_pesewas

    def eligible_for(self, goods_pesewas: int) -> tuple[bool, str]:
        """Dispatch gating: over cap / overdue / probation limits block
        new COD-cash offers only
        non-COD work keeps flowing (D9)."""
        if goods_pesewas > self.max_per_order_pesewas:
            return False, (
                "COD amount exceeds this rider's per-order limit "
                f"({self.max_per_order_pesewas} pesewas)"
                + (" during probation" if self.on_probation else "")
            )
        if self.overdue_pesewas > 0:
            return False, "Rider has overdue COD remittance"
        if self.outstanding_pesewas + goods_pesewas > self.cash_cap_pesewas:
            return False, "Rider would exceed the COD cash cap"
        return True, ""


def rider_cash_outstanding(db: Session, rider_id: UUID) -> int:
    """Unremitted goods cash held by the rider
    never negative."""
    collected, remitted = db.execute(
        select(
            func.coalesce(func.sum(CodCollection.collected_goods_pesewas), 0),
            func.coalesce(func.sum(CodCollection.remitted_pesewas), 0),
        ).where(
            CodCollection.rider_id == rider_id,
            CodCollection.method == "CASH",
        )
    ).one()
    return max(0, int(collected) - int(remitted))


def completed_delivery_count(db: Session, rider_id: UUID) -> int:
    return int(
        db.scalar(
            select(func.count(DeliveryTask.id)).where(
                DeliveryTask.assigned_rider_id == rider_id,
                DeliveryTask.status.in_(
                    [
                        DeliveryStatus.DELIVERED.value,
                        DeliveryStatus.RETURNED.value,
                    ]
                ),
            )
        )
        or 0
    )


def rider_cod_state(
    db: Session,
    *,
    rider: RiderProfile,
    config: MoneyConfig,
    now: datetime | None = None,
) -> RiderCodState:
    now = now or datetime.now(UTC)
    completed = completed_delivery_count(db, rider.id)
    created = _aware(rider.created_at) or now
    # Probation ends only when BOTH thresholds pass (whichever later).
    on_probation = (
        completed < config.cod_probation_deliveries
        or now - created < timedelta(days=config.cod_probation_days)
    )
    overdue = 0
    open_collections = db.scalars(
        select(CodCollection).where(
            CodCollection.rider_id == rider.id,
            CodCollection.method == "CASH",
            CodCollection.status.in_(["RECORDED", "PARTIALLY_REMITTED"]),
        )
    ).all()
    for collection in open_collections:
        due = _aware(collection.remit_due_at)
        if due is not None and due < now:
            overdue += (
                collection.collected_goods_pesewas - collection.remitted_pesewas
            )
    return RiderCodState(
        rider_id=rider.id,
        outstanding_pesewas=rider_cash_outstanding(db, rider.id),
        cash_cap_pesewas=(
            config.cod_probation_cash_cap_pesewas
            if on_probation
            else config.cod_rider_cash_cap_pesewas
        ),
        max_per_order_pesewas=(
            config.cod_probation_max_per_order_pesewas
            if on_probation
            else config.cod_cash_max_per_order_pesewas
        ),
        on_probation=on_probation,
        completed_deliveries=completed,
        overdue_pesewas=max(0, overdue),
    )


def _remit_due_at(
    collected_at: datetime, *, cap_hit: bool, config: MoneyConfig
) -> datetime:
    """Same day by the deadline (Accra = UTC), or within N hours of the
    cap being hit, whichever is earlier (decision D9 (settled 2026-12-23))."""
    hour, minute = (int(part) for part in config.cod_remit_deadline_time.split(":"))
    deadline = datetime.combine(
        collected_at.date(), time(hour, minute), tzinfo=UTC
    )
    if collected_at >= deadline:
        deadline += timedelta(days=1)
    if cap_hit:
        deadline = min(
            deadline,
            collected_at + timedelta(hours=config.cod_remit_after_cap_hours),
        )
    return deadline


# --- COD collection + delivery settlement ---------------------------------


@dataclass
class ExpectedCollection:
    goods_pesewas: int
    fee_pesewas: int  # delivery fee expected from the recipient
    cod_fee_pesewas: int  # COD fee expected from the recipient
    total_pesewas: int


# COD is collected from the recipient at the door: only once the
# parcel is picked up and still in the rider's hands. Recording a
# collection (or minting the COD-MoMo checkout) before pickup would
# book goods cash / a payable for a parcel the rider does not hold.
_COD_COLLECTABLE_STATUSES = frozenset({
    DeliveryStatus.PICKED_UP.value,
    DeliveryStatus.EN_ROUTE.value,
    DeliveryStatus.ARRIVING_DROPOFF.value,
})


def _assert_cod_collectable(task: DeliveryTask) -> None:
    if task.status not in _COD_COLLECTABLE_STATUSES:
        raise CodCollectionNotAllowed(
            "COD can only be collected after pickup and before delivery "
            f"completes (task is {task.status})"
        )


def expected_collection(
    order: CourierOrder, quote: CourierQuote
) -> ExpectedCollection:
    recipient_pays = quote.delivery_fee_payer == "RECIPIENT"
    fee = order.delivery_fee_pesewas if recipient_pays else 0
    cod_fee = order.cod_fee_pesewas if recipient_pays else 0
    goods = order.cod_amount_pesewas
    return ExpectedCollection(goods, fee, cod_fee, goods + fee + cod_fee)


def record_cod_collection(
    db: Session,
    *,
    order: CourierOrder,
    quote: CourierQuote,
    task: DeliveryTask,
    rider: RiderProfile,
    method: str,
    collected_total_pesewas: int,
    reference: str | None = None,
    idempotency_key: str | None = None,
    config: MoneyConfig,
    provider: PaymentProvider | None = None,
    now: datetime | None = None,
) -> CodCollection:
    """Record the exact-amount COD collection at the door (D9).

    Cash posts to the ledger immediately (goods cash held by the rider
    is the outstanding basis
    fee cash is netted at payout). COD_MOMO
    creates a payment intent and posts only when the signed webhook
    captures — the rider never holds that money.
    """
    now = now or datetime.now(UTC)
    key = idempotency_key or f"cod-collection:{order.id}"
    existing = db.scalar(
        select(CodCollection).where(CodCollection.idempotency_key == key)
    )
    if existing is not None:
        return existing
    if db.scalar(
        select(CodCollection.id).where(CodCollection.order_id == order.id)
    ):
        raise CodAlreadyCollected("COD already recorded for this order")
    _assert_cod_collectable(task)
    expected_method = {"COD_CASH": "CASH", "COD_MOMO": "MOMO"}.get(
        order.payment_method
    )
    if expected_method is None:
        raise MoneyError("Order does not collect COD")
    if method != expected_method:
        raise MoneyError(
            f"Order collects by {expected_method}, not {method}"
        )
    expected = expected_collection(order, quote)
    if collected_total_pesewas != expected.total_pesewas:
        raise CodAmountMismatch(
            f"Exact-amount collection: expected {expected.total_pesewas} "
            f"pesewas, recorded {collected_total_pesewas}"
        )
    limit = config.cod_limit_for(order.payment_method)
    if limit is not None and expected.goods_pesewas > limit:
        raise CodLimitExceeded(
            f"COD amount exceeds the {order.payment_method} limit"
        )

    collection = CodCollection(
        id=uuid4(),
        order_id=order.id,
        task_id=task.id,
        rider_id=rider.id,
        method=method,
        status="RECORDED" if method == "CASH" else "PENDING_PROVIDER",
        expected_goods_pesewas=expected.goods_pesewas,
        expected_fee_pesewas=expected.fee_pesewas,
        expected_cod_fee_pesewas=expected.cod_fee_pesewas,
        expected_total_pesewas=expected.total_pesewas,
        collected_total_pesewas=collected_total_pesewas,
        collected_goods_pesewas=expected.goods_pesewas if method == "CASH" else 0,
        remitted_pesewas=0,
        reference=reference,
        idempotency_key=key,
        collected_at=now,
        created_at=now,
        updated_at=now,
    )
    db.add(collection)
    db.flush()

    if method == "CASH":
        state = rider_cod_state(db, rider=rider, config=config, now=now)
        cap_hit = state.outstanding_pesewas >= state.cash_cap_pesewas
        collection.cap_hit_at = now if cap_hit else None
        collection.remit_due_at = _remit_due_at(
            now, cap_hit=cap_hit, config=config
        )
        fee_cash = expected.fee_pesewas + expected.cod_fee_pesewas
        entries: list[EntryLine] = [
            (rider_cash_account(rider.id), expected.goods_pesewas, 0),
            (rider_fee_cash_account(rider.id), fee_cash, 0),
            (
                sender_cod_payable_account(order.customer_user_id),
                0,
                expected.goods_pesewas,
            ),
        ]
        if quote.delivery_fee_payer == "RECIPIENT":
            entries.extend(
                _fee_split_lines(
                    order=order, quote=quote, rider_id=rider.id,
                    config=config, include_cod_fee=True,
                )
            )
        post_ledger(
            db,
            kind="COD_COLLECTED_CASH",
            idempotency_key=f"cod-collected:{order.id}",
            entries=entries,
            order_id=order.id,
            task_id=task.id,
            rider_id=rider.id,
            memo=f"COD cash collected for {order.reference}",
            now=now,
        )
        order.payment_state = "COLLECTED"
        order.updated_at = now
    else:
        intent = create_payment_intent(
            db,
            order=order,
            purpose="COD_COLLECTION",
            amount_pesewas=expected.total_pesewas,
            payer_phone_e164=quote.recipient_phone_e164,
            idempotency_key=f"cod-intent:{order.id}",
            config=config,
            provider=provider,
            now=now,
        )
        collection.payment_intent_id = intent.id
        collection.reference = reference or intent.provider_reference
    db.flush()
    return collection


def _settle_cod_momo_collection(
    db: Session,
    *,
    order: CourierOrder,
    task: DeliveryTask | None,
    collection: CodCollection,
    config: MoneyConfig,
    now: datetime,
) -> None:
    quote = db.get(CourierQuote, order.quote_id)
    intent = db.get(PaymentIntent, collection.payment_intent_id) \
        if collection.payment_intent_id else None
    fee = int((intent.intent_metadata or {}).get("actual_fee_pesewas", 0)) \
        if intent else 0
    # F-D4: recipient paid exact total; Bachs fee comes out of the
    # sender's goods payable, never added at the door.
    entries: list[EntryLine] = [
        (PROVIDER_CLEARING, collection.expected_total_pesewas - fee, 0),
        (
            sender_cod_payable_account(order.customer_user_id),
            0,
            max(0, collection.expected_goods_pesewas - fee),
        ),
    ]
    # If fee exceeds goods (tiny goods + recipient-pays delivery fee),
    # the excess is a platform expense so the ledger still balances.
    excess_fee = max(0, fee - collection.expected_goods_pesewas)
    if excess_fee:
        entries.append((PLATFORM_PROVIDER_FEE_EXPENSE, excess_fee, 0))
    if quote is not None and quote.delivery_fee_payer == "RECIPIENT":
        entries.extend(
            _fee_split_lines(
                order=order, quote=quote, rider_id=collection.rider_id,
                config=config, include_cod_fee=False,
            )
        )
    post_ledger(
        db,
        kind="COD_COLLECTED_MOMO",
        idempotency_key=f"cod-collected:{order.id}",
        entries=entries,
        order_id=order.id,
        task_id=task.id if task else None,
        rider_id=collection.rider_id,
        memo=f"COD MoMo captured for {order.reference}",
        now=now,
    )
    collection.status = "SETTLED_DIRECT"
    collection.collected_goods_pesewas = collection.expected_goods_pesewas
    collection.remitted_pesewas = collection.expected_goods_pesewas
    collection.updated_at = now
    order.payment_state = "COLLECTED"
    order.updated_at = now
    db.flush()


def settle_delivery_fee(
    db: Session,
    *,
    order: CourierOrder,
    quote: CourierQuote,
    task: DeliveryTask,
    rider: RiderProfile,
    config: MoneyConfig,
    include_cod_fee: bool = True,
    now: datetime | None = None,
) -> None:
    """Earn the delivery fee on DELIVERED for prepaid / sender-pays COD.

    Recipient-pays COD already split the fee inside the collection
    posting, so only a bought protection fee settles there. Sender-pays
    COD draws on escrow when the sender prepaid the fee by intent, else
    a receivable (invoiced to wallet/next order, design §5). Slice 8:
    the protection fee (decision D4 (settled 2026-12-23)) is earned into the claims
    reserve, funding the cover it bought.
    """
    now = now or datetime.now(UTC)
    protection_fee = order.protection_fee_pesewas
    if order.payment_method != "MOMO_PREPAID" and (
        quote.delivery_fee_payer == "RECIPIENT"
    ):
        if protection_fee > 0:
            escrow = -account_balance(db, order_escrow_account(order.id))
            from_escrow = min(max(escrow, 0), protection_fee)
            post_ledger(
                db,
                kind="PROTECTION_FEE_EARNED",
                idempotency_key=f"protection-fee:{order.id}",
                entries=[
                    (order_escrow_account(order.id), from_escrow, 0),
                    (
                        customer_receivable_account(order.customer_user_id),
                        protection_fee - from_escrow,
                        0,
                    ),
                    (PLATFORM_CLAIMS_RESERVE, 0, protection_fee),
                ],
                order_id=order.id,
                task_id=task.id,
                rider_id=rider.id,
                memo=f"Declared-value protection fee earned for {order.reference}",
                now=now,
            )
            db.flush()
        return
    fee = order.delivery_fee_pesewas
    cod_fee = (
        order.cod_fee_pesewas
        if include_cod_fee and order.payment_method == "COD_CASH"
        else 0
    )
    total = fee + cod_fee + protection_fee
    escrow = -account_balance(db, order_escrow_account(order.id))
    from_escrow = min(max(escrow, 0), total)
    entries: list[EntryLine] = [
        (order_escrow_account(order.id), from_escrow, 0),
        (
            customer_receivable_account(order.customer_user_id),
            total - from_escrow,
            0,
        ),
    ]
    entries.extend(
        _fee_split_lines(
            order=order, quote=quote, rider_id=rider.id,
            config=config, include_cod_fee=cod_fee > 0,
        )
    )
    if protection_fee > 0:
        entries.append((PLATFORM_CLAIMS_RESERVE, 0, protection_fee))
    post_ledger(
        db,
        kind="DELIVERY_FEE_EARNED",
        idempotency_key=f"delivery-fee:{order.id}",
        entries=entries,
        order_id=order.id,
        task_id=task.id,
        rider_id=rider.id,
        memo=f"Delivery fee earned for {order.reference}",
        now=now,
    )
    db.flush()


def record_remittance(
    db: Session,
    *,
    rider: RiderProfile,
    amount_pesewas: int,
    method: str = "MOMO",
    reference: str | None = None,
    idempotency_key: str | None = None,
    config: MoneyConfig,
    now: datetime | None = None,
) -> CodRemittance:
    """Record rider remittance, allocated FIFO across open collections.

    Over-remittance is rejected outright: rider cash outstanding is
    never silently negative.
    """
    now = now or datetime.now(UTC)
    if amount_pesewas <= 0:
        raise MoneyError("Remittance amount must be positive")
    key = idempotency_key or f"remittance:{rider.id}:{uuid4().hex}"
    existing = db.scalar(
        select(CodRemittance).where(CodRemittance.idempotency_key == key)
    )
    if existing is not None:
        return existing
    outstanding = rider_cash_outstanding(db, rider.id)
    if amount_pesewas > outstanding:
        raise OverRemittance(
            f"Remittance {amount_pesewas} exceeds outstanding cash "
            f"{outstanding} pesewas"
        )
    remittance = CodRemittance(
        id=uuid4(),
        rider_id=rider.id,
        amount_pesewas=amount_pesewas,
        method=method,
        reference=reference,
        idempotency_key=key,
        created_at=now,
    )
    db.add(remittance)
    db.flush()
    remaining = amount_pesewas
    open_collections = db.scalars(
        select(CodCollection)
        .where(
            CodCollection.rider_id == rider.id,
            CodCollection.method == "CASH",
            CodCollection.status.in_(["RECORDED", "PARTIALLY_REMITTED"]),
        )
        .order_by(CodCollection.collected_at.asc(), CodCollection.created_at.asc())
    ).all()
    for collection in open_collections:
        if remaining <= 0:
            break
        due = collection.collected_goods_pesewas - collection.remitted_pesewas
        allocated = min(due, remaining)
        if allocated <= 0:
            continue
        db.add(
            CodRemittanceAllocation(
                id=uuid4(),
                remittance_id=remittance.id,
                collection_id=collection.id,
                amount_pesewas=allocated,
                created_at=now,
            )
        )
        collection.remitted_pesewas += allocated
        collection.status = (
            "REMITTED"
            if collection.remitted_pesewas >= collection.collected_goods_pesewas
            else "PARTIALLY_REMITTED"
        )
        collection.updated_at = now
        remaining -= allocated
    if remaining != 0:  # pragma: no cover - guarded by outstanding check
        raise OverRemittance("Remittance could not be fully allocated")
    post_ledger(
        db,
        kind="COD_REMITTED",
        idempotency_key=f"cod-remitted:{remittance.id}",
        entries=[
            (PROVIDER_CLEARING, amount_pesewas, 0),
            (rider_cash_account(rider.id), 0, amount_pesewas),
        ],
        rider_id=rider.id,
        memo="COD goods cash remitted by rider",
        now=now,
    )
    db.flush()
    return remittance


# --- Fee charging (cancel / wait / return, from recorded amounts) --------


def charge_fee(
    db: Session,
    *,
    order: CourierOrder,
    task: DeliveryTask | None,
    rider: RiderProfile | None,
    kind: str,
    amount_pesewas: int,
    rider_share_pesewas: int,
    idempotency_key: str,
    config: MoneyConfig,
    now: datetime | None = None,
) -> FeeCharge | None:
    """Charge one recorded fee: escrow first (prepaid), else receivable.

    Rider share is credited to rider earnings
    the platform keeps the
    remainder. Zero fees record nothing. Idempotent per key.
    """
    now = now or datetime.now(UTC)
    if amount_pesewas <= 0:
        return None
    existing = db.scalar(
        select(FeeCharge).where(FeeCharge.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing
    rider_share = min(rider_share_pesewas, amount_pesewas) if rider else 0
    escrow = -account_balance(db, order_escrow_account(order.id))
    from_escrow = min(max(escrow, 0), amount_pesewas)
    source = "ESCROW" if from_escrow == amount_pesewas else "RECEIVABLE"
    entries: list[EntryLine] = [
        (order_escrow_account(order.id), from_escrow, 0),
        (
            customer_receivable_account(order.customer_user_id),
            amount_pesewas - from_escrow,
            0,
        ),
    ]
    if rider is not None and rider_share > 0:
        entries.append((rider_earnings_account(rider.id), 0, rider_share))
    entries.append(
        (PLATFORM_FEE_REVENUE, 0, amount_pesewas - rider_share)
    )
    transaction, _ = post_ledger(
        db,
        kind=f"{kind}_FEE_CHARGED",
        idempotency_key=f"fee:{idempotency_key}",
        entries=entries,
        order_id=order.id,
        task_id=task.id if task else None,
        rider_id=rider.id if rider else None,
        memo=f"{kind} fee charged for {order.reference}",
        now=now,
    )
    charge = FeeCharge(
        id=uuid4(),
        order_id=order.id,
        rider_id=rider.id if rider else None,
        kind=kind,
        amount_pesewas=amount_pesewas,
        rider_share_pesewas=rider_share,
        source=source,
        state="CHARGED",
        ledger_transaction_id=transaction.id,
        idempotency_key=idempotency_key,
        created_at=now,
    )
    db.add(charge)
    db.flush()
    return charge


def _assigned_rider(db: Session, task: DeliveryTask) -> RiderProfile | None:
    if task.assigned_rider_id is None:
        return None
    return db.get(RiderProfile, task.assigned_rider_id)


def charge_cancel_fee(
    db: Session,
    *,
    order: CourierOrder,
    task: DeliveryTask,
    config: MoneyConfig,
    now: datetime | None = None,
) -> FeeCharge | None:
    """Charge the slice-5 recorded cancel fee (D2 stage amount).

    Assumption (flagged for Abdul): the en-route cancel fee is split
    like the delivery fee — rider 85% for the wasted trip, platform
    the remainder
    the GH₵14 rider minimum does not apply to a fee
    smaller than the minimum fare.
    """
    now = now or datetime.now(UTC)
    if order.cancel_fee_state != "RECORDED_UNPAID" or (
        order.cancel_fee_pesewas <= 0
    ):
        return None
    pricing = _pricing_from_snapshot(db.get(CourierQuote, order.quote_id))
    rider_share = round(
        order.cancel_fee_pesewas * pricing.rider_share_percent / 100
    )
    charge = charge_fee(
        db,
        order=order,
        task=task,
        rider=_assigned_rider(db, task),
        kind="CANCEL",
        amount_pesewas=order.cancel_fee_pesewas,
        rider_share_pesewas=rider_share,
        idempotency_key=f"cancel-fee:{order.id}",
        config=config,
        now=now,
    )
    if charge is not None:
        order.cancel_fee_state = "CHARGED"
        order.updated_at = now
        db.flush()
    return charge


def charge_wait_and_return_fees(
    db: Session,
    *,
    order: CourierOrder,
    quote: CourierQuote,
    task: DeliveryTask,
    rider: RiderProfile,
    config: MoneyConfig,
    now: datetime | None = None,
) -> list[FeeCharge]:
    """Charge wait + return fees on RETURNED, and credit the rider.

    Wait fee: 5 free minutes, GH₵0.40/min, cap GH₵8 (settled D2),
    credited wholly to the rider who waited (assumption, flagged).
    Return fare: same formula as the outbound fare, capped at the
    original fee
    rider share 85% min GH₵14 like a delivery leg.
    Doorstep refusal therefore costs the sender delivery + return
    (design §5 / D9 brief)
    COD goods money is not collected.
    """
    now = now or datetime.now(UTC)
    pricing = _pricing_from_snapshot(quote)
    charges: list[FeeCharge] = []
    arrived = _aware(task.arriving_dropoff_at)
    unable = _aware(task.unable_at)
    if arrived is not None and unable is not None:
        minutes = max(0, int((unable - arrived).total_seconds()) // 60)
        wait_fee = compute_wait_fee_pesewas(minutes, pricing)
        charge = charge_fee(
            db,
            order=order,
            task=task,
            rider=rider,
            kind="WAIT",
            amount_pesewas=wait_fee,
            rider_share_pesewas=wait_fee,
            idempotency_key=f"wait-fee:{order.id}",
            config=config,
            now=now,
        )
        if charge is not None:
            charges.append(charge)
    return_fare = compute_return_fare_pesewas(
        order.delivery_fee_pesewas, quote.distance_m, pricing
    )
    charge = charge_fee(
        db,
        order=order,
        task=task,
        rider=rider,
        kind="RETURN",
        amount_pesewas=return_fare,
        rider_share_pesewas=compute_rider_earnings_pesewas(
            return_fare, pricing
        ),
        idempotency_key=f"return-fee:{order.id}",
        config=config,
        now=now,
    )
    if charge is not None:
        charges.append(charge)
    return charges


# --- Refunds ---------------------------------------------------------------


def refund_order(
    db: Session,
    *,
    order: CourierOrder,
    amount_pesewas: int,
    reason: str,
    idempotency_key: str,
    config: MoneyConfig,
    provider: PaymentProvider | None = None,
    now: datetime | None = None,
) -> Refund:
    """Refund captured escrow through the provider interface (stub).

    Never refunds more than the escrow still holds, so fees already
    charged from escrow and earlier refunds are respected.
    """
    now = now or datetime.now(UTC)
    stored_key = idempotency_key
    existing = db.scalar(select(Refund).where(
        Refund.idempotency_key.in_(
            [stored_key, f"{stored_key}|YP-{order.reference}-REFUND"])))
    if existing is not None:
        return existing
    idempotency_key = f"{stored_key}|YP-{order.reference}-REFUND"
    if amount_pesewas <= 0:
        raise MoneyError("Refund amount must be positive")
    escrow = -account_balance(db, order_escrow_account(order.id))
    if amount_pesewas > escrow:
        raise RefundExceedsCaptured(
            f"Refund {amount_pesewas} exceeds captured escrow {escrow} pesewas"
        )
    provider = provider or provider_for(config)
    captured_intent = db.scalar(
        select(PaymentIntent)
        .where(
            PaymentIntent.order_id == order.id,
            PaymentIntent.status == "CAPTURED",
        )
        .order_by(PaymentIntent.captured_at.desc())
    )
    if captured_intent is not None:
        prior = db.scalar(select(Refund).where(
            Refund.payment_intent_id == captured_intent.id,
            Refund.status.in_(["RECORDED", "PROCESSED"])))
        if prior is not None:
            raise MoneyError(
                 "This payment already has a refund; Bachs non-card "
                "payments allow one refund per payment")
    charge_id = (captured_intent.intent_metadata or {}).get("charge_id") \
        if captured_intent else None
    refund_reference = f"YP-{order.reference}-REFUND"[:128]
    provider_reference = provider.refund(
        provider_reference=(
            captured_intent.provider_reference if captured_intent else None
        ),
        amount_pesewas=amount_pesewas,
        reason=reason, charge_id=charge_id, reference=refund_reference,
    )
    transaction, _ = post_ledger(
        db,
        kind="REFUND",
        idempotency_key=f"refund:{idempotency_key}",
        entries=[
            (order_escrow_account(order.id), amount_pesewas, 0),
            (PROVIDER_CLEARING, 0, amount_pesewas),
        ],
        order_id=order.id,
        memo=f"Refund for {order.reference}: {reason}",
        now=now,
    )
    refund = Refund(
        id=uuid4(),
        order_id=order.id,
        payment_intent_id=captured_intent.id if captured_intent else None,
        amount_pesewas=amount_pesewas,
        reason=reason,
        status="RECORDED" if provider.name == "bachs" else "PROCESSED",
        provider_reference=provider_reference,
        ledger_transaction_id=transaction.id,
        idempotency_key=idempotency_key,
        created_at=now,
        updated_at=now,
    )
    db.add(refund)
    if escrow - amount_pesewas == 0 and order.payment_state == "PAID":
        order.payment_state = "REFUNDED"
        order.updated_at = now
    db.flush()
    return refund


def auto_refund_escrow_remainder(
    db: Session,
    *,
    order: CourierOrder,
    reason: str,
    idempotency_key: str,
    config: MoneyConfig,
    provider: PaymentProvider | None = None,
    now: datetime | None = None,
) -> Refund | None:
    """Refund whatever prepaid escrow remains (cancel / no-rider expiry)."""
    escrow = -account_balance(db, order_escrow_account(order.id))
    if escrow <= 0:
        return None
    return refund_order(
        db,
        order=order,
        amount_pesewas=escrow,
        reason=reason,
        idempotency_key=idempotency_key,
        config=config,
        provider=provider,
        now=now,
    )


# --- Rider earnings + payout batches ---------------------------------------


def rider_earnings_summary(
    db: Session,
    *,
    rider: RiderProfile,
    config: MoneyConfig,
    now: datetime | None = None,
) -> dict:
    state = rider_cod_state(db, rider=rider, config=config, now=now)
    return {
        "rider_id": rider.id,
        "earnings_owed_pesewas": rider_earnings_owed(db, rider.id),
        "fee_cash_held_pesewas": account_balance(
            db, rider_fee_cash_account(rider.id)
        ),
        "cod_cash_outstanding_pesewas": state.outstanding_pesewas,
        "cod_cash_cap_pesewas": state.cash_cap_pesewas,
        "cod_max_per_order_pesewas": state.max_per_order_pesewas,
        "cod_on_probation": state.on_probation,
        "cod_overdue_pesewas": state.overdue_pesewas,
        "completed_deliveries": state.completed_deliveries,
    }


def create_payout_batch(
    db: Session,
    *,
    rider_ids: list[UUID] | None = None,
    idempotency_key: str,
    created_by_user_id: UUID | None = None,
    config: MoneyConfig,
    provider: PaymentProvider | None = None,
    now: datetime | None = None,
) -> PayoutBatch:
    """Pay out rider earnings, netting fee cash already in hand.

    Gross earnings owed, minus fee cash the rider already holds from
    recipient-pays COD, is the net MoMo payout through the provider
    interface (fake stub in v1 — recorded, no money moves). A rider
    whose fee cash covers all earnings gets a zero-net item that
    clears both balances
    net is never negative.
    """
    now = now or datetime.now(UTC)
    existing = db.scalar(
        select(PayoutBatch).where(PayoutBatch.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing
    provider = provider or provider_for(config)
    if rider_ids is None:
        rider_ids = list(db.scalars(select(RiderProfile.id)).all())
    batch = PayoutBatch(
        id=uuid4(),
        status="RECORDED",
        provider=provider.name,
        idempotency_key=idempotency_key,
        created_by_user_id=created_by_user_id,
        created_at=now,
        updated_at=now,
    )
    db.add(batch)
    db.flush()
    total_gross = total_offset = total_net = 0
    for rider_id in rider_ids:
        gross = rider_earnings_owed(db, rider_id)
        if gross <= 0:
            continue
        fee_cash = account_balance(db, rider_fee_cash_account(rider_id))
        offset = min(max(fee_cash, 0), gross)
        net = gross - offset
        if net < config.rider_payout_minimum_pesewas and net > 0:
            continue  # below payout minimum; balance carries forward
        rider = db.get(RiderProfile, rider_id)
        user = db.get(User, rider.user_id) if rider else None
        if net > 0 and provider.name != "bachs":
            provider.payout(
                amount_pesewas=net,
                destination=user.phone_e164 if user else str(rider_id),
                reference=f"payout:{batch.id}:{rider_id}",
            )
        transaction, _ = post_ledger(
            db,
            kind="RIDER_PAYOUT",
            idempotency_key=f"payout:{batch.id}:{rider_id}",
            entries=[
                (rider_earnings_account(rider_id), gross, 0),
                (rider_fee_cash_account(rider_id), 0, offset),
                (PROVIDER_CLEARING, 0, net),
            ],
            rider_id=rider_id,
            memo="Rider earnings payout recorded for manual weekly MoMo (fee cash netted)",
            now=now,
        )
        db.add(
            PayoutItem(
                id=uuid4(),
                batch_id=batch.id,
                rider_id=rider_id,
                gross_pesewas=gross,
                cash_offset_pesewas=offset,
                net_pesewas=net,
                status="PAID",
                ledger_transaction_id=transaction.id,
                created_at=now,
            )
        )
        total_gross += gross
        total_offset += offset
        total_net += net
    batch.total_gross_pesewas = total_gross
    batch.total_cash_offset_pesewas = total_offset
    batch.total_net_pesewas = total_net
    batch.status = "PAID"
    batch.paid_at = now
    batch.provider_reference = f"{provider.name}_batch_{batch.id.hex[:12]}"
    batch.updated_at = now
    db.flush()
    return batch


# --- Summaries + reconciliation --------------------------------------------


def order_money_summary(db: Session, *, order: CourierOrder) -> dict:
    collection = db.scalar(
        select(CodCollection).where(CodCollection.order_id == order.id)
    )
    fees = db.scalars(
        select(FeeCharge)
        .where(FeeCharge.order_id == order.id)
        .order_by(FeeCharge.created_at.asc())
    ).all()
    refunds = db.scalars(
        select(Refund)
        .where(Refund.order_id == order.id)
        .order_by(Refund.created_at.asc())
    ).all()
    intents = db.scalars(
        select(PaymentIntent)
        .where(PaymentIntent.order_id == order.id)
        .order_by(PaymentIntent.created_at.asc())
    ).all()
    return {
        "order_id": order.id,
        "reference": order.reference,
        "payment_method": order.payment_method,
        "payment_state": order.payment_state,
        "delivery_fee_pesewas": order.delivery_fee_pesewas,
        "cod_amount_pesewas": order.cod_amount_pesewas,
        "cod_fee_pesewas": order.cod_fee_pesewas,
        "total_collectable_pesewas": order.total_collectable_pesewas,
        "escrow_held_pesewas": -account_balance(
            db, order_escrow_account(order.id)
        ),
        "cancel_fee_pesewas": order.cancel_fee_pesewas,
        "cancel_fee_state": order.cancel_fee_state,
        "collection": collection,
        "fee_charges": fees,
        "refunds": refunds,
        "payment_intents": intents,
    }


def reconciliation(
    db: Session, *, config: MoneyConfig, now: datetime | None = None
) -> dict:
    """Admin reconciliation view: ledger balance + COD/escrow/payables."""
    now = now or datetime.now(UTC)
    total_debit, total_credit = db.execute(
        select(
            func.coalesce(func.sum(LedgerEntry.debit_pesewas), 0),
            func.coalesce(func.sum(LedgerEntry.credit_pesewas), 0),
        )
    ).one()
    account_rows = db.execute(
        select(
            LedgerEntry.account_key,
            func.sum(LedgerEntry.debit_pesewas)
            - func.sum(LedgerEntry.credit_pesewas),
        ).group_by(LedgerEntry.account_key)
    ).all()
    balances = {account: int(balance) for account, balance in account_rows}

    def total_for(suffix: str) -> int:
        return sum(
            balance
            for account, balance in balances.items()
            if account.endswith(suffix)
        )

    open_collections = db.scalars(
        select(CodCollection)
        .where(
            CodCollection.status.in_(
                ["RECORDED", "PARTIALLY_REMITTED", "PENDING_PROVIDER"]
            )
        )
        .order_by(CodCollection.remit_due_at.asc())
    ).all()
    overdue = [
        collection
        for collection in open_collections
        if _aware(collection.remit_due_at) is not None
        and _aware(collection.remit_due_at) < now
    ]
    intent_counts = dict(
        db.execute(
            select(PaymentIntent.status, func.count(PaymentIntent.id)).group_by(
                PaymentIntent.status
            )
        ).all()
    )
    return {
        "ledger_total_debit_pesewas": int(total_debit),
        "ledger_total_credit_pesewas": int(total_credit),
        "ledger_balanced": int(total_debit) == int(total_credit),
        "account_balances": balances,
        "provider_clearing_pesewas": balances.get(PROVIDER_CLEARING, 0),
        "escrow_held_pesewas": -total_for(":escrow"),
        "sender_cod_payable_pesewas": -total_for(":cod_payable"),
        "rider_earnings_owed_pesewas": -total_for(":earnings"),
        "rider_cash_outstanding_pesewas": total_for(":cash"),
        "customer_receivables_pesewas": total_for(":receivable"),
        "claims_reserve_pesewas": -balances.get(PLATFORM_CLAIMS_RESERVE, 0),
        "open_cod_collections": open_collections,
        "overdue_cod_collections": overdue,
        "payment_intents_by_status": {
            status: int(count) for status, count in intent_counts.items()
        },
    }


def void_open_intents(
    db: Session, *, order: CourierOrder, now: datetime | None = None
) -> int:
    """Cancel unpaid intents (e.g. prepaid order cancelled pre-capture)."""
    now = now or datetime.now(UTC)
    intents = db.scalars(
        select(PaymentIntent).where(
            PaymentIntent.order_id == order.id,
            PaymentIntent.status.in_(["REQUIRES_PAYMENT", "PROCESSING"]),
        )
    ).all()
    for intent in intents:
        intent.status = "CANCELLED"
        intent.updated_at = now
    db.flush()
    return len(intents)


def list_payment_intents(db: Session, *, limit: int = 100) -> list[PaymentIntent]:
    return list(db.scalars(select(PaymentIntent)
                .order_by(PaymentIntent.created_at.desc()).limit(limit)).all())


def list_webhook_events(db: Session, *, limit: int = 100) -> list[PaymentWebhookEvent]:
    return list(db.scalars(select(PaymentWebhookEvent)
                .order_by(PaymentWebhookEvent.created_at.desc()).limit(limit)).all())


def reverify_payment_intent(
    db: Session, *, intent: PaymentIntent, config: MoneyConfig,
    provider: PaymentProvider | None = None, now: datetime | None = None,
) -> dict:
    """Ask Bachs for the checkout state and capture if it succeeded."""
    now = now or datetime.now(UTC)
    if intent.status == "CAPTURED":
        return {"intent_id": str(intent.id), "status": intent.status,
                "captured": False, "detail": "Already captured"}
    checkout_id = (intent.intent_metadata or {}).get("checkout_id")
    if not checkout_id:
        raise MoneyError("Payment intent has no Bachs checkout_id to re-verify")
    provider = provider or provider_for(config)
    remote = provider.retrieve_intent(checkout_id=checkout_id)
    captured = False
    if remote.status == "CAPTURED":
        if remote.amount_pesewas != intent.amount_pesewas:
            raise MoneyError("Bachs amount does not match intent; held for ops")
        captured = _capture_intent(
            db, intent=intent, config=config, now=now,
            fee_pesewas=remote.fee_pesewas, charge_id=remote.charge_id,
            source="reverify", provider=provider)
    elif remote.status in {"FAILED", "EXPIRED"}:
        intent.status = remote.status
        intent.updated_at = now
    db.flush()
    return {"intent_id": str(intent.id), "status": intent.status,
            "remote_status": remote.status, "captured": captured,
            "detail": "Re-verified with Bachs"}


def mark_payment_paid(
    db: Session, *, intent: PaymentIntent, evidence_reference: str,
    config: MoneyConfig, now: datetime | None = None,
) -> PaymentIntent:
    """Evidence-based manual capture
    idempotent, never double-credits."""
    if not evidence_reference.strip():
        raise MoneyError("Mark-paid needs dashboard evidence reference")
    now = now or datetime.now(UTC)
    if intent.status != "CAPTURED":
        metadata = dict(intent.intent_metadata or {})
        metadata["mark_paid_evidence"] = evidence_reference.strip()
        intent.intent_metadata = metadata
        _capture_intent(db, intent=intent, config=config, now=now,
                        source="manual_mark_paid")
        _record_webhook_event(
            db, provider_name=intent.provider,
            event_id=f"manual:{intent.id}", event_type="manual.mark_paid",
            intent=intent, status="PROCESSED",
            payload={"evidence_reference": evidence_reference.strip()}, now=now)
    db.flush()
    return intent


def reconcile_pending_payments(
    db: Session, *, config: MoneyConfig,
    provider: PaymentProvider | None = None,
    now: datetime | None = None, limit: int = 50,
) -> dict:
    """Sweep pending Bachs intents only
    stop hard on 403/429."""
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(seconds=config.payment_reconcile_after_seconds)
    intents = db.scalars(
        select(PaymentIntent).where(
            PaymentIntent.provider == "bachs",
            PaymentIntent.status.in_(["REQUIRES_PAYMENT", "PROCESSING"]),
            PaymentIntent.created_at <= cutoff,
        ).order_by(PaymentIntent.created_at.asc()).limit(limit)).all()
    provider = provider or provider_for(config)
    checked = captured = closed = 0
    stopped: str | None = None
    for intent in intents:
        checkout_id = (intent.intent_metadata or {}).get("checkout_id")
        if not checkout_id:
            continue
        try:
            remote = provider.retrieve_intent(checkout_id=checkout_id)
        except ProviderError as exc:
            if exc.provider_status in {403, 429}:
                stopped = f"Bachs returned {exc.provider_status}; sweep stopped"
                break
            continue
        checked += 1
        if remote.status == "CAPTURED" and \
                remote.amount_pesewas == intent.amount_pesewas:
            if _capture_intent(db, intent=intent, config=config, now=now,
                               fee_pesewas=remote.fee_pesewas,
                               charge_id=remote.charge_id,
                               source="reconciler", provider=provider):
                captured += 1
        elif remote.status in {"FAILED", "EXPIRED"}:
            intent.status = remote.status
            intent.updated_at = now
            closed += 1
    db.flush()
    return {"checked": checked, "captured": captured, "closed": closed,
            "pending_seen": len(intents), "stopped": stopped}


def cod_momo_checkout(
    db: Session, *, order: CourierOrder, quote: CourierQuote,
    task: DeliveryTask, rider: RiderProfile, config: MoneyConfig,
    provider: PaymentProvider | None = None, now: datetime | None = None,
) -> tuple[CodCollection, PaymentIntent | None]:
    """Create/reuse the doorstep Bachs checkout for a COD-MoMo order."""
    now = now or datetime.now(UTC)
    collection = db.scalar(select(CodCollection).where(
        CodCollection.order_id == order.id))
    if collection is not None and collection.status == "SETTLED_DIRECT":
        # Already paid: polling/replay stays readable after delivery.
        intent = db.get(PaymentIntent, collection.payment_intent_id) \
            if collection.payment_intent_id else None
        return collection, intent
    _assert_cod_collectable(task)
    if collection is not None and collection.payment_intent_id:
        intent = db.get(PaymentIntent, collection.payment_intent_id)
        if intent is not None and intent.status in {
                "REQUIRES_PAYMENT", "PROCESSING", "CAPTURED"}:
            return collection, intent
        intent = create_payment_intent(
            db, order=order, purpose="COD_COLLECTION",
            amount_pesewas=collection.expected_total_pesewas,
            idempotency_key=f"cod-momo:{order.id}:{uuid4().hex}",
            payer_phone_e164=quote.recipient_phone_e164,
            config=config, provider=provider, now=now)
        collection.payment_intent_id = intent.id
        collection.reference = intent.provider_reference
        collection.status = "PENDING_PROVIDER"
        collection.updated_at = now
        db.flush()
        return collection, intent
    expected = expected_collection(order, quote)
    collection = record_cod_collection(
        db, order=order, quote=quote, task=task, rider=rider,
        method="MOMO", collected_total_pesewas=expected.total_pesewas,
        reference=None, idempotency_key=f"cod-collection:{order.id}",
        config=config, provider=provider, now=now)
    intent = db.get(PaymentIntent, collection.payment_intent_id) \
        if collection.payment_intent_id else None
    return collection, intent

def cod_collection_settled(db: Session, order_id: UUID) -> bool:
    collection = db.scalar(select(CodCollection).where(
        CodCollection.order_id == order_id))
    return collection is not None and collection.status == "SETTLED_DIRECT"
