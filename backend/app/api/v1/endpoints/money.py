"""Money endpoints (design §5/§6, slice 7).

Customer: create a prepaid payment intent, read own order money.
Provider: signed webhook (no user auth
signature is the auth).
Rider: record COD collection, earnings, COD remittance.
Admin: reconciliation, payout batches, refunds — each behind its own
permission (slice-1 pattern, no implicit admin shortcut).
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.admin.audit import record_admin_audit
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.deliveries.models import DeliveryTask
from app.modules.identity.dependencies import (
    PERMISSION_MONEY_PAYOUT,
    PERMISSION_MONEY_RECONCILE,
    PERMISSION_MONEY_REFUND,
    get_current_user,
    require_permission,
)
from app.modules.identity.models import User
from app.modules.identity.phone_numbers import (
    InvalidPhoneNumber,
    normalize_ghana_mobile_number,
)
from app.modules.money.config import MoneyConfig
from app.modules.money.models import (
    CodCollection,
    CodRemittance,
    FeeCharge,
    PaymentIntent,
    PayoutBatch,
    PayoutItem,
    Refund,
)
from app.modules.money.providers import ProviderError, WebhookVerificationError
from app.modules.money.schemas import (
    CodCollectionCreate,
    CodCollectionResponse,
    CodMomoCheckoutResponse,
    FeeChargeResponse,
    MarkPaidCreate,
    OrderMoneyResponse,
    PaymentConfigResponse,
    PaymentIntentCreate,
    PaymentIntentResponse,
    PayoutBatchCreate,
    PayoutBatchResponse,
    PayoutItemResponse,
    ReconcileResponse,
    ReconciliationResponse,
    RefundCreate,
    RefundResponse,
    RemittanceCreate,
    RemittanceResponse,
    RiderEarningsHistoryEntry,
    RiderEarningsResponse,
    WebhookEventResponse,
    WebhookResponse,
)
from app.modules.money.service import (
    MoneyError,
    cod_momo_checkout,
    create_payment_intent,
    create_payout_batch,
    handle_webhook,
    list_payment_intents,
    list_webhook_events,
    mark_payment_paid,
    order_money_summary,
    payment_availability,
    prepaid_intent_for_order,
    reconcile_pending_payments,
    reconciliation,
    record_cod_collection,
    record_remittance,
    refund_order,
    reverify_payment_intent,
    rider_cash_outstanding,
    rider_earnings_summary,
)
from app.modules.riders.models import RiderProfile

router = APIRouter(tags=["money"])


def _config() -> MoneyConfig:
    return MoneyConfig.from_settings(get_settings())


def _raise(error: Exception) -> HTTPException:
    return HTTPException(
        status_code=getattr(error, "status_code", 422),
        detail={"code": getattr(error, "code", "MONEY_ERROR"), "detail": str(error)},
    )


def _owned_order(db: Session, user: User, order_id: UUID) -> CourierOrder:
    order = db.scalar(
        select(CourierOrder).where(
            CourierOrder.id == order_id,
            CourierOrder.customer_user_id == user.id,
        )
    )
    if order is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "ORDER_NOT_FOUND", "detail": "Order not found"},
        )
    return order


def _owned_rider(db: Session, user_id: UUID) -> RiderProfile:
    rider = db.scalar(select(RiderProfile).where(RiderProfile.user_id == user_id))
    if rider is None:
        raise HTTPException(status_code=404, detail="Rider application not found")
    return rider


def _intent_response(intent: PaymentIntent) -> PaymentIntentResponse:
    metadata = intent.intent_metadata or {}
    return PaymentIntentResponse(
        id=intent.id,
        order_id=intent.order_id,
        purpose=intent.purpose,
        amount_pesewas=intent.amount_pesewas,
        currency=intent.currency,
        provider=intent.provider,
        provider_reference=intent.provider_reference,
        status=intent.status,
        instructions=metadata.get("instructions"),
        checkout_url=metadata.get("checkout_url"),
        checkout_id=metadata.get("checkout_id"),
        estimated_fee_pesewas=int(metadata.get("estimated_fee_pesewas", 0)),
        actual_fee_pesewas=metadata.get("actual_fee_pesewas"),
        expires_at=intent.expires_at,
        captured_at=intent.captured_at,
        created_at=intent.created_at,
    )


def _collection_response(collection: CodCollection) -> CodCollectionResponse:
    return CodCollectionResponse(
        id=collection.id,
        order_id=collection.order_id,
        task_id=collection.task_id,
        rider_id=collection.rider_id,
        method=collection.method,
        status=collection.status,
        expected_goods_pesewas=collection.expected_goods_pesewas,
        expected_fee_pesewas=collection.expected_fee_pesewas,
        expected_cod_fee_pesewas=collection.expected_cod_fee_pesewas,
        expected_total_pesewas=collection.expected_total_pesewas,
        collected_total_pesewas=collection.collected_total_pesewas,
        collected_goods_pesewas=collection.collected_goods_pesewas,
        remitted_pesewas=collection.remitted_pesewas,
        outstanding_pesewas=max(
            0,
            collection.collected_goods_pesewas - collection.remitted_pesewas,
        )
        if collection.method == "CASH"
        else 0,
        reference=collection.reference,
        collected_at=collection.collected_at,
        remit_due_at=collection.remit_due_at,
    )


def _fee_response(charge: FeeCharge) -> FeeChargeResponse:
    return FeeChargeResponse(
        id=charge.id,
        kind=charge.kind,
        amount_pesewas=charge.amount_pesewas,
        rider_share_pesewas=charge.rider_share_pesewas,
        source=charge.source,
        state=charge.state,
        created_at=charge.created_at,
    )


def _refund_response(refund: Refund) -> RefundResponse:
    return RefundResponse(
        id=refund.id,
        order_id=refund.order_id,
        amount_pesewas=refund.amount_pesewas,
        reason=refund.reason,
        status=refund.status,
        provider_reference=refund.provider_reference,
        created_at=refund.created_at,
    )


# --- Customer ---------------------------------------------------------------


@router.post(
    "/courier/orders/{order_id}/payment-intents",
    response_model=PaymentIntentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_order_payment_intent(
    order_id: UUID,
    payload: PaymentIntentCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaymentIntentResponse:
    order = _owned_order(db, current_user, order_id)
    payer_phone = None
    if payload.payer_phone:
        try:
            payer_phone = normalize_ghana_mobile_number(payload.payer_phone)
        except InvalidPhoneNumber as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": "INVALID_PHONE", "detail": str(exc)},
            ) from exc
    try:
        if payload.purpose == "PREPAID_DELIVERY_FEE":
            intent = prepaid_intent_for_order(
                db,
                order=order,
                payer_phone_e164=payer_phone,
                idempotency_key=idempotency_key,
                config=_config(),
            )
        elif payload.purpose == "DELIVERY_FEE":
            # COD sender-pays: sender may prepay fee + cash-COD fee.
            if order.payment_method == "MOMO_PREPAID":
                raise MoneyError("Prepaid orders use PREPAID_DELIVERY_FEE")
            intent = create_payment_intent(
                db,
                order=order,
                purpose="DELIVERY_FEE",
                amount_pesewas=order.delivery_fee_pesewas + order.cod_fee_pesewas,
                payer_phone_e164=payer_phone,
                idempotency_key=idempotency_key,
                config=_config(),
            )
        else:
            raise MoneyError(f"Unsupported payment purpose {payload.purpose}")
    except (MoneyError, ProviderError) as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(intent)
    return _intent_response(intent)


@router.get(
    "/courier/orders/{order_id}/money", response_model=OrderMoneyResponse
)
def get_order_money(
    order_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderMoneyResponse:
    order = _owned_order(db, current_user, order_id)
    summary = order_money_summary(db, order=order)
    return OrderMoneyResponse(
        order_id=summary["order_id"],
        reference=summary["reference"],
        payment_method=summary["payment_method"],
        payment_state=summary["payment_state"],
        delivery_fee_pesewas=summary["delivery_fee_pesewas"],
        cod_amount_pesewas=summary["cod_amount_pesewas"],
        cod_fee_pesewas=summary["cod_fee_pesewas"],
        total_collectable_pesewas=summary["total_collectable_pesewas"],
        escrow_held_pesewas=summary["escrow_held_pesewas"],
        cancel_fee_pesewas=summary["cancel_fee_pesewas"],
        cancel_fee_state=summary["cancel_fee_state"],
        collection=(
            _collection_response(summary["collection"])
            if summary["collection"] is not None
            else None
        ),
        fee_charges=[_fee_response(c) for c in summary["fee_charges"]],
        refunds=[_refund_response(r) for r in summary["refunds"]],
        payment_intents=[
            _intent_response(i) for i in summary["payment_intents"]
        ],
    )


# --- Provider webhook --------------------------------------------------------


@router.post(
    "/payments/webhooks/{provider_name}", response_model=WebhookResponse
)
async def payment_webhook(
    provider_name: str,
    request: Request,
    db: Session = Depends(get_db),
) -> WebhookResponse:
    body = await request.body()
    try:
        result = handle_webhook(
            db,
            provider_name=provider_name,
            headers=dict(request.headers),
            body=body,
            config=_config(),
        )
    except WebhookVerificationError as error:
        db.commit()  # keep the signature-failure audit row
        raise _raise(error) from error
    except (MoneyError, ProviderError) as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    if result.http_status != 200:
        raise HTTPException(
            status_code=result.http_status,
            detail={"code": "WEBHOOK_RETRY", "detail": result.detail},
        )
    return WebhookResponse(
        status=result.status, replayed=result.replayed, detail=result.detail
    )


# --- Rider -------------------------------------------------------------------


@router.post(
    "/deliveries/{task_id}/cod-collection",
    response_model=CodCollectionResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_cod_collection(
    task_id: UUID,
    payload: CodCollectionCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CodCollectionResponse:
    rider = _owned_rider(db, current_user.id)
    task = db.get(DeliveryTask, task_id)
    if task is None or task.assigned_rider_id != rider.id or (
        task.source_id is None
    ):
        raise HTTPException(
            status_code=404,
            detail={"code": "JOB_NOT_FOUND", "detail": "Delivery job not found"},
        )
    order = db.get(CourierOrder, task.source_id)
    quote = db.get(CourierQuote, order.quote_id)
    try:
        collection = record_cod_collection(
            db,
            order=order,
            quote=quote,
            task=task,
            rider=rider,
            method=payload.method,
            collected_total_pesewas=payload.collected_total_pesewas,
            reference=payload.reference,
            idempotency_key=idempotency_key,
            config=_config(),
        )
    except (MoneyError, ProviderError) as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(collection)
    return _collection_response(collection)


@router.get("/riders/me/earnings", response_model=RiderEarningsResponse)
def get_my_earnings(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RiderEarningsResponse:
    rider = _owned_rider(db, current_user.id)
    summary = rider_earnings_summary(db, rider=rider, config=_config())
    return RiderEarningsResponse(**summary)


@router.get(
    "/riders/me/earnings/history",
    response_model=list[RiderEarningsHistoryEntry],
)
def get_my_earnings_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RiderEarningsHistoryEntry]:
    """Per-job earnings from delivered tasks (quote snapshot share +
    cash-COD fee rider share, mirroring _fee_split_lines) and COD
    actually collected. Newest first, capped at 100."""
    rider = _owned_rider(db, current_user.id)
    config = _config()
    rows = db.execute(
        select(DeliveryTask, CourierOrder, CourierQuote)
        .join(CourierOrder, CourierOrder.delivery_task_id == DeliveryTask.id)
        .join(CourierQuote, CourierQuote.id == CourierOrder.quote_id)
        .where(
            DeliveryTask.assigned_rider_id == rider.id,
            DeliveryTask.delivered_at.is_not(None),
        )
        .order_by(DeliveryTask.delivered_at.desc())
        .limit(100)
    ).all()
    cod_by_task = {
        c.task_id: c.collected_total_pesewas
        for c in db.scalars(
            select(CodCollection).where(CodCollection.rider_id == rider.id)
        ).all()
    }
    entries = []
    for task, order, quote in rows:
        earnings = quote.rider_earnings_estimate_pesewas
        if order.cod_fee_pesewas > 0:
            earnings += min(
                config.cod_fee_rider_share_pesewas, order.cod_fee_pesewas
            )
        entries.append(
            RiderEarningsHistoryEntry(
                task_id=task.id,
                reference=order.reference,
                completed_at=task.delivered_at,
                earnings_pesewas=earnings,
                cod_collected_pesewas=cod_by_task.get(task.id, 0),
            )
        )
    return entries


@router.post(
    "/riders/me/cod-remittance",
    response_model=RemittanceResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_cod_remittance(
    payload: RemittanceCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RemittanceResponse:
    rider = _owned_rider(db, current_user.id)
    try:
        remittance: CodRemittance = record_remittance(
            db,
            rider=rider,
            amount_pesewas=payload.amount_pesewas,
            method=payload.method,
            reference=payload.reference,
            idempotency_key=idempotency_key,
            config=_config(),
        )
    except (MoneyError, ProviderError) as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(remittance)
    return RemittanceResponse(
        id=remittance.id,
        rider_id=remittance.rider_id,
        amount_pesewas=remittance.amount_pesewas,
        method=remittance.method,
        reference=remittance.reference,
        outstanding_after_pesewas=rider_cash_outstanding(db, rider.id),
        created_at=remittance.created_at,
    )


# --- Admin (permission-gated, slice-1 pattern) -------------------------------


@router.get(
    "/admin/money/reconciliation", response_model=ReconciliationResponse
)
def get_reconciliation(
    _admin: User = Depends(require_permission(PERMISSION_MONEY_RECONCILE)),
    db: Session = Depends(get_db),
) -> ReconciliationResponse:
    result = reconciliation(db, config=_config())
    return ReconciliationResponse(
        ledger_total_debit_pesewas=result["ledger_total_debit_pesewas"],
        ledger_total_credit_pesewas=result["ledger_total_credit_pesewas"],
        ledger_balanced=result["ledger_balanced"],
        account_balances=result["account_balances"],
        provider_clearing_pesewas=result["provider_clearing_pesewas"],
        escrow_held_pesewas=result["escrow_held_pesewas"],
        sender_cod_payable_pesewas=result["sender_cod_payable_pesewas"],
        rider_earnings_owed_pesewas=result["rider_earnings_owed_pesewas"],
        rider_cash_outstanding_pesewas=result["rider_cash_outstanding_pesewas"],
        customer_receivables_pesewas=result["customer_receivables_pesewas"],
        claims_reserve_pesewas=result["claims_reserve_pesewas"],
        open_cod_collections=[
            _collection_response(c) for c in result["open_cod_collections"]
        ],
        overdue_cod_collections=[
            _collection_response(c)
            for c in result["overdue_cod_collections"]
        ],
        payment_intents_by_status=result["payment_intents_by_status"],
    )


@router.get(
    "/admin/money/cod-collections",
    response_model=list[CodCollectionResponse],
)
def list_cod_collections(
    _admin: User = Depends(require_permission(PERMISSION_MONEY_RECONCILE)),
    db: Session = Depends(get_db),
) -> list[CodCollectionResponse]:
    collections = db.scalars(
        select(CodCollection)
        .order_by(CodCollection.collected_at.desc())
        .limit(200)
    ).all()
    return [_collection_response(c) for c in collections]


@router.post(
    "/admin/money/payout-batches",
    response_model=PayoutBatchResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_payout_batch(
    payload: PayoutBatchCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    admin: User = Depends(require_permission(PERMISSION_MONEY_PAYOUT)),
    db: Session = Depends(get_db),
) -> PayoutBatchResponse:
    if not idempotency_key:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "IDEMPOTENCY_KEY_REQUIRED",
                "detail": "Payout batches require an Idempotency-Key header",
            },
        )
    try:
        batch: PayoutBatch = create_payout_batch(
            db,
            rider_ids=payload.rider_ids,
            idempotency_key=idempotency_key,
            created_by_user_id=admin.id,
            config=_config(),
        )
    except (MoneyError, ProviderError) as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(batch)
    items = db.scalars(
        select(PayoutItem).where(PayoutItem.batch_id == batch.id)
    ).all()
    return PayoutBatchResponse(
        id=batch.id,
        status=batch.status,
        provider=batch.provider,
        provider_reference=batch.provider_reference,
        total_gross_pesewas=batch.total_gross_pesewas,
        total_cash_offset_pesewas=batch.total_cash_offset_pesewas,
        total_net_pesewas=batch.total_net_pesewas,
        items=[
            PayoutItemResponse(
                rider_id=item.rider_id,
                gross_pesewas=item.gross_pesewas,
                cash_offset_pesewas=item.cash_offset_pesewas,
                net_pesewas=item.net_pesewas,
                status=item.status,
            )
            for item in items
        ],
        paid_at=batch.paid_at,
        created_at=batch.created_at,
    )


@router.post(
    "/admin/money/refunds",
    response_model=RefundResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_refund(
    payload: RefundCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    _admin: User = Depends(require_permission(PERMISSION_MONEY_REFUND)),
    db: Session = Depends(get_db),
) -> RefundResponse:
    if not idempotency_key:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "IDEMPOTENCY_KEY_REQUIRED",
                "detail": "Refunds require an Idempotency-Key header",
            },
        )
    order = db.get(CourierOrder, payload.order_id)
    if order is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "ORDER_NOT_FOUND", "detail": "Order not found"},
        )
    try:
        refund = refund_order(
            db,
            order=order,
            amount_pesewas=payload.amount_pesewas,
            reason=payload.reason,
            idempotency_key=idempotency_key,
            config=_config(),
        )
    except (MoneyError, ProviderError) as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(refund)
    return _refund_response(refund)


@router.get("/payments/config", response_model=PaymentConfigResponse)
def get_payment_config() -> PaymentConfigResponse:
    return PaymentConfigResponse(**payment_availability(_config()))


@router.post(
    "/deliveries/{task_id}/cod-momo-checkout",
    response_model=CodMomoCheckoutResponse,
)
def post_cod_momo_checkout(
    task_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CodMomoCheckoutResponse:
    rider = _owned_rider(db, current_user.id)
    task = db.get(DeliveryTask, task_id)
    if task is None or task.assigned_rider_id != rider.id or task.source_id is None:
        raise HTTPException(status_code=404, detail={
            "code": "JOB_NOT_FOUND", "detail": "Delivery job not found"})
    order = db.get(CourierOrder, task.source_id)
    quote = db.get(CourierQuote, order.quote_id)
    if order.payment_method != "COD_MOMO":
        raise HTTPException(status_code=422, detail={
            "code": "NOT_COD_MOMO", "detail": "Order is not COD-MoMo"})
    config = _config()
    try:
        collection, intent = cod_momo_checkout(
            db, order=order, quote=quote, task=task, rider=rider, config=config)
    except (MoneyError, ProviderError) as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(collection)
    if intent is not None:
        db.refresh(intent)
    fee = config.provider_fee_for(collection.expected_total_pesewas)
    return CodMomoCheckoutResponse(
        collection=_collection_response(collection),
        intent=_intent_response(intent) if intent else None,
        checkout_url=(intent.intent_metadata or {}).get("checkout_url")
        if intent else None,
        amount_pesewas=collection.expected_total_pesewas,
        goods_pesewas=collection.expected_goods_pesewas,
        estimated_bachs_fee_pesewas=fee,
        sender_payable_after_fee_pesewas=max(
            0, collection.expected_goods_pesewas - fee),
        settled=collection.status == "SETTLED_DIRECT",
    )


@router.get("/admin/money/payment-intents",
            response_model=list[PaymentIntentResponse])
def get_admin_payment_intents(
    _admin: User = Depends(require_permission(PERMISSION_MONEY_RECONCILE)),
    db: Session = Depends(get_db),
) -> list[PaymentIntentResponse]:
    return [_intent_response(i) for i in list_payment_intents(db)]


@router.get("/admin/money/webhook-events",
            response_model=list[WebhookEventResponse])
def get_admin_webhook_events(
    _admin: User = Depends(require_permission(PERMISSION_MONEY_RECONCILE)),
    db: Session = Depends(get_db),
) -> list[WebhookEventResponse]:
    return [WebhookEventResponse(
        id=e.id, provider=e.provider, provider_event_id=e.provider_event_id,
        event_type=e.event_type, payment_intent_id=e.payment_intent_id,
        status=e.status, created_at=e.created_at)
        for e in list_webhook_events(db)]


@router.post("/admin/money/reconcile", response_model=ReconcileResponse)
def post_admin_reconcile(
    admin: User = Depends(require_permission(PERMISSION_MONEY_RECONCILE)),
    db: Session = Depends(get_db),
) -> ReconcileResponse:
    try:
        result = reconcile_pending_payments(db, config=_config())
    except (MoneyError, ProviderError) as error:
        db.rollback()
        raise _raise(error) from error
    record_admin_audit(db, actor_user_id=admin.id, action="money.reconcile",
                       entity_type="payment_intents", metadata=result)
    db.commit()
    return ReconcileResponse(**result)


@router.post("/admin/money/payment-intents/{intent_id}/reverify")
def post_admin_reverify(
    intent_id: UUID,
    admin: User = Depends(require_permission(PERMISSION_MONEY_RECONCILE)),
    db: Session = Depends(get_db),
) -> dict:
    intent = db.get(PaymentIntent, intent_id)
    if intent is None:
        raise HTTPException(status_code=404, detail="Payment intent not found")
    try:
        result = reverify_payment_intent(db, intent=intent, config=_config())
    except (MoneyError, ProviderError) as error:
        db.rollback()
        raise _raise(error) from error
    record_admin_audit(db, actor_user_id=admin.id, action="money.reverify",
                       entity_type="payment_intent", entity_id=intent.id,
                       metadata=result)
    db.commit()
    return result


@router.post("/admin/money/payment-intents/{intent_id}/mark-paid",
             response_model=PaymentIntentResponse)
def post_admin_mark_paid(
    intent_id: UUID, payload: MarkPaidCreate,
    admin: User = Depends(require_permission(PERMISSION_MONEY_RECONCILE)),
    db: Session = Depends(get_db),
) -> PaymentIntentResponse:
    intent = db.get(PaymentIntent, intent_id)
    if intent is None:
        raise HTTPException(status_code=404, detail="Payment intent not found")
    try:
        intent = mark_payment_paid(
            db, intent=intent, evidence_reference=payload.evidence_reference,
            config=_config())
    except (MoneyError, ProviderError) as error:
        db.rollback()
        raise _raise(error) from error
    record_admin_audit(
        db, actor_user_id=admin.id, action="money.mark_paid",
        entity_type="payment_intent", entity_id=intent.id,
        reason=payload.evidence_reference,
        metadata={"evidence_reference": payload.evidence_reference})
    db.commit()
    db.refresh(intent)
    return _intent_response(intent)
