"""Admin live board / task list / dispatch monitor reads (F4 gaps).

Read-only aggregation over existing tables — no new schema. Every
caller is permission-gated at the endpoint (``deliveries.ops``) and
the view itself is audit-logged there. Phone numbers are never
included: contact reveal stays in the job flow (D7), logged.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.state_machine import (
    ACTIVE_ASSIGNMENT_STATUSES,
    TERMINAL_STATUSES,
    DeliveryStatus,
)
from app.modules.dispatch.models import DispatchOffer, RiderAvailability
from app.modules.dispatch.service import DispatchConfig, eligibility_diagnostics
from app.modules.money.config import MoneyConfig
from app.modules.money.models import CodCollection
from app.modules.riders.models import RiderDocument, RiderProfile

STALE_RIDER_SECONDS = 60
STUCK_SEARCHING_MINUTES = 5
STUCK_TASK_MINUTES = 45


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:  # SQLite drops tzinfo
        return value.replace(tzinfo=UTC)
    return value


def _rider_name(rider: RiderProfile | None) -> str | None:
    return f"{rider.first_name} {rider.last_name}" if rider else None


def _cod_outstanding_by_rider(db: Session) -> dict[UUID, int]:
    rows = db.execute(
        select(
            CodCollection.rider_id,
            func.coalesce(func.sum(CodCollection.collected_goods_pesewas), 0),
            func.coalesce(func.sum(CodCollection.remitted_pesewas), 0),
        )
        .where(CodCollection.method == "CASH")
        .group_by(CodCollection.rider_id)
    ).all()
    return {rid: max(0, int(c) - int(r)) for rid, c, r in rows}


def _completed_by_rider(db: Session) -> dict[UUID, int]:
    rows = db.execute(
        select(DeliveryTask.assigned_rider_id, func.count(DeliveryTask.id))
        .where(
            DeliveryTask.assigned_rider_id.is_not(None),
            DeliveryTask.status.in_(
                [DeliveryStatus.DELIVERED.value, DeliveryStatus.RETURNED.value]
            ),
        )
        .group_by(DeliveryTask.assigned_rider_id)
    ).all()
    return {rid: int(n) for rid, n in rows}


def _cash_cap(
    rider: RiderProfile, completed: int, config: MoneyConfig, now: datetime
) -> int:
    created = _aware(rider.created_at) or now
    on_probation = (
        completed < config.cod_probation_deliveries
        or now - created < timedelta(days=config.cod_probation_days)
    )
    return (
        config.cod_probation_cash_cap_pesewas
        if on_probation
        else config.cod_rider_cash_cap_pesewas
    )


def _task_dict(
    task: DeliveryTask,
    order: CourierOrder | None,
    quote: CourierQuote | None,
    rider: RiderProfile | None,
    timeline: list[dict],
) -> dict:
    return {
        "task_id": task.id,
        "order_id": order.id if order else None,
        "reference": order.reference if order else None,
        "status": task.status,
        "assigned_rider_id": task.assigned_rider_id,
        "rider_name": _rider_name(rider),
        "pickup_area": quote.pickup_area if quote else None,
        "pickup_city": quote.pickup_city if quote else None,
        "dropoff_area": quote.dropoff_area if quote else None,
        "dropoff_city": quote.dropoff_city if quote else None,
        "pickup": (
            {
                "latitude": float(quote.pickup_latitude),
                "longitude": float(quote.pickup_longitude),
            }
            if quote
            else None
        ),
        "dropoff": (
            {
                "latitude": float(quote.dropoff_latitude),
                "longitude": float(quote.dropoff_longitude),
            }
            if quote
            else None
        ),
        "payment_method": order.payment_method if order else None,
        "payment_state": order.payment_state if order else None,
        "cod_amount_pesewas": order.cod_amount_pesewas if order else 0,
        "delivery_fee_pesewas": order.delivery_fee_pesewas if order else 0,
        "declared_value_pesewas": quote.declared_value_pesewas if quote else 0,
        "protection_selected": order.protection_selected if order else False,
        "proof_type": task.proof_type,
        "version": task.version,
        "searching_started_at": _aware(task.searching_started_at),
        "assigned_at": _aware(task.assigned_at),
        "picked_up_at": _aware(task.picked_up_at),
        "delivered_at": _aware(task.delivered_at),
        "returned_at": _aware(task.returned_at),
        "created_at": _aware(task.created_at),
        "updated_at": _aware(task.updated_at),
        "timeline": timeline,
    }


def _load_task_parts(db: Session, tasks: list[DeliveryTask]):
    orders: dict[UUID, CourierOrder] = {}
    quotes: dict[UUID, CourierQuote] = {}
    order_ids = [t.source_id for t in tasks if t.source_id is not None]
    if order_ids:
        for order in db.scalars(
            select(CourierOrder).where(CourierOrder.id.in_(order_ids))
        ).all():
            orders[order.id] = order
        quote_ids = [o.quote_id for o in orders.values()]
        if quote_ids:
            for quote in db.scalars(
                select(CourierQuote).where(CourierQuote.id.in_(quote_ids))
            ).all():
                quotes[quote.id] = quote
    riders: dict[UUID, RiderProfile] = {}
    rider_ids = {t.assigned_rider_id for t in tasks if t.assigned_rider_id}
    if rider_ids:
        for rider in db.scalars(
            select(RiderProfile).where(RiderProfile.id.in_(rider_ids))
        ).all():
            riders[rider.id] = rider
    timelines: dict[UUID, list[dict]] = {t.id: [] for t in tasks}
    if tasks:
        events = db.scalars(
            select(DeliveryEvent)
            .where(DeliveryEvent.task_id.in_([t.id for t in tasks]))
            .order_by(DeliveryEvent.task_id, DeliveryEvent.seq)
        ).all()
        for event in events:
            timelines[event.task_id].append(
                {
                    "status": event.to_status,
                    "at": _aware(event.created_at),
                    "actor_type": event.actor_type,
                    "note": event.reason,
                }
            )
    return orders, quotes, riders, timelines


def _task_dicts(db: Session, tasks: list[DeliveryTask]) -> list[dict]:
    orders, quotes, riders, timelines = _load_task_parts(db, tasks)
    out = []
    for task in tasks:
        order = orders.get(task.source_id) if task.source_id else None
        quote = quotes.get(order.quote_id) if order else None
        rider = riders.get(task.assigned_rider_id) if task.assigned_rider_id else None
        out.append(_task_dict(task, order, quote, rider, timelines[task.id]))
    return out


def list_admin_tasks(
    db: Session,
    *,
    status: str | None = None,
    rider_id: UUID | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[dict], int]:
    query = select(DeliveryTask)
    count_query = select(func.count(DeliveryTask.id))
    if status:
        query = query.where(DeliveryTask.status == status)
        count_query = count_query.where(DeliveryTask.status == status)
    if rider_id:
        query = query.where(DeliveryTask.assigned_rider_id == rider_id)
        count_query = count_query.where(
            DeliveryTask.assigned_rider_id == rider_id
        )
    total = int(db.scalar(count_query) or 0)
    tasks = db.scalars(
        query.order_by(DeliveryTask.updated_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return _task_dicts(db, list(tasks)), total


def admin_task_detail(db: Session, task_id: UUID) -> dict | None:
    task = db.get(DeliveryTask, task_id)
    if task is None:
        return None
    detail = _task_dicts(db, [task])[0]
    offers = db.scalars(
        select(DispatchOffer)
        .where(DispatchOffer.task_id == task.id)
        .order_by(DispatchOffer.offered_at.desc())
        .limit(50)
    ).all()
    detail["offers"] = _offer_dicts(db, list(offers))
    collection = None
    if task.source_id is not None:
        collection = db.scalar(
            select(CodCollection).where(CodCollection.order_id == task.source_id)
        )
    detail["cod_collection"] = (
        {
            "status": collection.status,
            "method": collection.method,
            "expected_total_pesewas": collection.expected_total_pesewas,
            "collected_total_pesewas": collection.collected_total_pesewas,
            "outstanding_pesewas": max(
                0,
                collection.collected_goods_pesewas - collection.remitted_pesewas,
            ),
            "remit_due_at": _aware(collection.remit_due_at),
        }
        if collection
        else None
    )
    return detail


def _offer_dicts(db: Session, offers: list[DispatchOffer]) -> list[dict]:
    rider_ids = {o.rider_id for o in offers}
    task_ids = {o.task_id for o in offers}
    riders = {
        r.id: r
        for r in db.scalars(
            select(RiderProfile).where(RiderProfile.id.in_(rider_ids))
        ).all()
    } if rider_ids else {}
    references: dict[UUID, str | None] = {}
    if task_ids:
        tasks = db.scalars(
            select(DeliveryTask).where(DeliveryTask.id.in_(task_ids))
        ).all()
        order_ids = [t.source_id for t in tasks if t.source_id is not None]
        orders = {
            o.id: o
            for o in db.scalars(
                select(CourierOrder).where(CourierOrder.id.in_(order_ids))
            ).all()
        } if order_ids else {}
        for task in tasks:
            order = orders.get(task.source_id) if task.source_id else None
            references[task.id] = order.reference if order else None
    return [
        {
            "offer_id": offer.id,
            "task_id": offer.task_id,
            "reference": references.get(offer.task_id),
            "rider_id": offer.rider_id,
            "rider_name": _rider_name(riders.get(offer.rider_id)),
            "status": offer.status,
            "ring_m": offer.ring_m,
            "distance_to_pickup_m": offer.distance_m,
            "offered_at": _aware(offer.offered_at),
            "expires_at": _aware(offer.expires_at),
            "responded_at": _aware(offer.responded_at),
        }
        for offer in offers
    ]


def dispatch_monitor(
    db: Session,
    *,
    limit: int = 100,
    now: datetime | None = None,
    config: DispatchConfig | None = None,
) -> dict:
    now = now or datetime.now(UTC)
    config = config or DispatchConfig()
    offers = db.scalars(
        select(DispatchOffer)
        .order_by(DispatchOffer.offered_at.desc())
        .limit(limit)
    ).all()
    live = [
        o for o in offers
        if o.status == "OFFERED" and (_aware(o.expires_at) or now) > now
    ]
    searching = int(
        db.scalar(
            select(func.count(DeliveryTask.id)).where(
                DeliveryTask.status == DeliveryStatus.SEARCHING.value
            )
        )
        or 0
    )
    online = int(
        db.scalar(
            select(func.count(RiderAvailability.rider_id)).where(
                RiderAvailability.is_online.is_(True)
            )
        )
        or 0
    )
    # Per-searching-task eligibility verdicts: why no offer was made
    # must be visible, not silent (2026-12-26 smoke diagnosis).
    searching_rows = db.scalars(
        select(DeliveryTask)
        .where(DeliveryTask.status == DeliveryStatus.SEARCHING.value)
        .order_by(DeliveryTask.searching_started_at.asc())
        .limit(20)
    ).all()
    references: dict[UUID, str | None] = {}
    pickup_areas: dict[UUID, str | None] = {}
    order_ids = [t.source_id for t in searching_rows if t.source_id]
    if order_ids:
        orders = {
            o.id: o
            for o in db.scalars(
                select(CourierOrder).where(CourierOrder.id.in_(order_ids))
            ).all()
        }
        quotes = {
            q.id: q
            for q in db.scalars(
                select(CourierQuote).where(
                    CourierQuote.id.in_(
                        [o.quote_id for o in orders.values()]
                    )
                )
            ).all()
        } if orders else {}
        for task in searching_rows:
            order = orders.get(task.source_id) if task.source_id else None
            references[task.id] = order.reference if order else None
            quote = quotes.get(order.quote_id) if order else None
            pickup_areas[task.id] = quote.pickup_area if quote else None
    diagnostics = [
        {
            "task_id": task.id,
            "reference": references.get(task.id),
            "pickup_area": pickup_areas.get(task.id),
            "searching_started_at": _aware(task.searching_started_at),
            "riders": eligibility_diagnostics(
                db, task, config=config, now=now
            ),
        }
        for task in searching_rows
    ]
    return {
        "generated_at": now,
        "online_riders": online,
        "searching_tasks": searching,
        "live_offers": len(live),
        "expired_offers": sum(1 for o in offers if o.status == "EXPIRED"),
        "declined_offers": sum(1 for o in offers if o.status == "DECLINED"),
        "offers": _offer_dicts(db, list(offers)),
        "diagnostics": diagnostics,
    }


def admin_board(
    db: Session,
    *,
    money_config: MoneyConfig,
    now: datetime | None = None,
    task_limit: int = 200,
    rider_limit: int = 200,
    offer_limit: int = 100,
) -> dict:
    now = now or datetime.now(UTC)
    terminal = [s.value for s in TERMINAL_STATUSES]
    tasks = db.scalars(
        select(DeliveryTask)
        .where(DeliveryTask.status.not_in(terminal))
        .order_by(DeliveryTask.updated_at.desc())
        .limit(task_limit)
    ).all()
    task_dicts = _task_dicts(db, list(tasks))
    active_ref: dict[UUID, str | None] = {}
    for task, view in zip(tasks, task_dicts, strict=True):
        if task.assigned_rider_id and DeliveryStatus(task.status) in (
            ACTIVE_ASSIGNMENT_STATUSES
        ):
            active_ref[task.assigned_rider_id] = view["reference"]

    riders = db.scalars(
        select(RiderProfile)
        .where(RiderProfile.status != "REJECTED")
        .order_by(RiderProfile.created_at.desc())
        .limit(rider_limit)
    ).all()
    availability = {
        a.rider_id: a
        for a in db.scalars(select(RiderAvailability)).all()
    }
    documents: dict[UUID, list[dict]] = {}
    if riders:
        for doc in db.scalars(
            select(RiderDocument).where(
                RiderDocument.rider_id.in_([r.id for r in riders])
            )
        ).all():
            documents.setdefault(doc.rider_id, []).append(
                {
                    "id": doc.id,
                    "type": doc.document_type,
                    "status": doc.status,
                    "expires_on": doc.expires_on,
                }
            )
    outstanding = _cod_outstanding_by_rider(db)
    completed = _completed_by_rider(db)
    rider_dicts = []
    for rider in riders:
        avail = availability.get(rider.id)
        rider_dicts.append(
            {
                "rider_id": rider.id,
                "name": _rider_name(rider),
                "status": rider.status,
                "is_online": bool(avail and avail.is_online),
                "latitude": (
                    float(avail.last_latitude)
                    if avail and avail.last_latitude is not None
                    else None
                ),
                "longitude": (
                    float(avail.last_longitude)
                    if avail and avail.last_longitude is not None
                    else None
                ),
                "last_location_at": _aware(avail.last_location_at) if avail else None,
                "active_task_reference": active_ref.get(rider.id),
                "cod_outstanding_pesewas": outstanding.get(rider.id, 0),
                "cod_cap_pesewas": _cash_cap(
                    rider, completed.get(rider.id, 0), money_config, now
                ),
                "documents": documents.get(rider.id, []),
            }
        )

    offers = db.scalars(
        select(DispatchOffer)
        .order_by(DispatchOffer.offered_at.desc())
        .limit(offer_limit)
    ).all()
    offer_dicts = _offer_dicts(db, list(offers))

    alerts: list[dict] = []
    for rider in rider_dicts:
        if rider["is_online"]:
            last = rider["last_location_at"]
            age = (now - last).total_seconds() if last else float("inf")
            if age > STALE_RIDER_SECONDS:
                alerts.append(
                    {
                        "id": f"stale-{rider['rider_id']}",
                        "severity": "warning",
                        "kind": "STALE_RIDER",
                        "title": f"{rider['name']} location stale",
                        "detail": f"Online but no fix for {int(age)}s.",
                        "reference": None,
                    }
                )
        if rider["cod_outstanding_pesewas"] >= rider["cod_cap_pesewas"]:
            alerts.append(
                {
                    "id": f"cap-{rider['rider_id']}",
                    "severity": "critical",
                    "kind": "CASH_CAP",
                    "title": f"{rider['name']} at COD cash cap",
                    "detail": "Blocked from new COD offers until remit (D9).",
                    "reference": None,
                }
            )
    for view in task_dicts:
        created = view["created_at"] or now
        updated = view["updated_at"] or now
        if view["status"] == "SEARCHING" and (
            now - created > timedelta(minutes=STUCK_SEARCHING_MINUTES)
        ):
            alerts.append(
                {
                    "id": f"search-{view['task_id']}",
                    "severity": "critical",
                    "kind": "NO_RIDER",
                    "title": f"{view['reference']} searching too long",
                    "detail": "No rider accepted — check online riders.",
                    "reference": view["reference"],
                }
            )
        elif view["status"] != "SEARCHING" and (
            now - updated > timedelta(minutes=STUCK_TASK_MINUTES)
        ):
            alerts.append(
                {
                    "id": f"stuck-{view['task_id']}",
                    "severity": "warning",
                    "kind": "STUCK_TASK",
                    "title": f"{view['reference']} stuck in {view['status']}",
                    "detail": "No progress past the stuck threshold.",
                    "reference": view["reference"],
                }
            )
    alerts.sort(key=lambda a: 0 if a["severity"] == "critical" else 1)

    live_offers = sum(
        1
        for o in offer_dicts
        if o["status"] == "OFFERED" and (o["expires_at"] or now) > now
    )
    return {
        "generated_at": now,
        "kpis": {
            "online_riders": sum(1 for r in rider_dicts if r["is_online"]),
            "active_tasks": sum(
                1
                for t in task_dicts
                if DeliveryStatus(t["status"]) in ACTIVE_ASSIGNMENT_STATUSES
            ),
            "searching_tasks": sum(
                1 for t in task_dicts if t["status"] == "SEARCHING"
            ),
            "live_offers": live_offers,
            "expired_offers": sum(
                1 for o in offer_dicts if o["status"] == "EXPIRED"
            ),
            "declined_offers": sum(
                1 for o in offer_dicts if o["status"] == "DECLINED"
            ),
            "cod_cash_outstanding_pesewas": sum(outstanding.values()),
            "alerts": len(alerts),
        },
        "alerts": alerts,
        "riders": rider_dicts,
        "tasks": task_dicts,
        "offers": offer_dicts,
    }
