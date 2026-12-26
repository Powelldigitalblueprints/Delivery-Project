"""Courier quote and order models (design §1, §7).

A quote is an immutable snapshot: sender/recipient, pickup/dropoff,
package, attestation, distance estimate and the full pricing config it
was computed with. Confirming a quote creates exactly one courier order
and one delivery task (slice 2) in SEARCHING; the order mirrors the task
status for listing. Money is integer pesewas throughout.

Slice 7 (money) records the cash-COD fee on quote/order (decision D9,
settled 2026-12-23: GH₵2.00, split rider/platform) and enforces the
D4/D9 caps as config defaults. Slice 8
(claims) adds optional declared-value protection selection/fee
(decision D4, settled 2026-12-23: 3% min GH₵5, acceptance to
GH₵2,000 when protected)
so the claims cover cap has a recorded source of truth; it is called
"declared-value protection", never insurance (brief's regulatory note).
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.modules.deliveries.models import JSONVariant

PAYMENT_METHODS = ("MOMO_PREPAID", "COD_CASH", "COD_MOMO")
_PAYMENT_LIST = ", ".join(f"'{method}'" for method in PAYMENT_METHODS)


class CourierQuote(Base):
    __tablename__ = "courier_quotes"
    __table_args__ = (
        CheckConstraint(
            "status IN ('QUOTED', 'CONFIRMED', 'EXPIRED')",
            name="ck_courier_quotes_status",
        ),
        CheckConstraint(
            f"payment_method IN ({_PAYMENT_LIST})",
            name="ck_courier_quotes_payment_method",
        ),
        CheckConstraint(
            "delivery_fee_payer IN ('SENDER', 'RECIPIENT')",
            name="ck_courier_quotes_delivery_fee_payer",
        ),
        CheckConstraint(
            "package_category IN ('PARCEL', 'FOOD', 'ELECTRONICS', 'CLOTHING', "
            "'FRAGILE_GOODS', 'OTHER')",
            name="ck_courier_quotes_package_category",
        ),
        CheckConstraint(
            "package_size_band IN ('SMALL', 'MEDIUM', 'LARGE')",
            name="ck_courier_quotes_package_size_band",
        ),
        CheckConstraint(
            "package_weight_kg > 0 AND package_weight_kg <= 15",
            name="ck_courier_quotes_package_weight",
        ),
        CheckConstraint(
            "declared_value_pesewas >= 0 AND cod_amount_pesewas >= 0 "
            "AND delivery_fee_pesewas >= 0 AND total_collectable_pesewas >= 0",
            name="ck_courier_quotes_amounts_nonnegative",
        ),
        CheckConstraint(
            "currency = 'GHS'",
            name="ck_courier_quotes_currency",
        ),
        Index("ix_courier_quotes_customer_created", "customer_user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    customer_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="QUOTED")

    # Sender / recipient snapshots (recipient required up front: PIN + SMS).
    sender_name: Mapped[str] = mapped_column(String(160), nullable=False)
    sender_phone_e164: Mapped[str] = mapped_column(String(20), nullable=False)
    recipient_name: Mapped[str] = mapped_column(String(160), nullable=False)
    recipient_phone_e164: Mapped[str] = mapped_column(String(20), nullable=False)

    # Pickup / dropoff snapshots; coordinates are required for dispatch.
    pickup_address_text: Mapped[str] = mapped_column(String(480), nullable=False)
    pickup_area: Mapped[str] = mapped_column(String(120), nullable=False)
    pickup_city: Mapped[str] = mapped_column(String(120), nullable=False)
    pickup_landmark: Mapped[str | None] = mapped_column(String(240))
    pickup_ghana_post_gps: Mapped[str | None] = mapped_column(String(16))
    pickup_latitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    pickup_longitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    dropoff_address_text: Mapped[str] = mapped_column(String(480), nullable=False)
    dropoff_area: Mapped[str] = mapped_column(String(120), nullable=False)
    dropoff_city: Mapped[str] = mapped_column(String(120), nullable=False)
    dropoff_landmark: Mapped[str | None] = mapped_column(String(240))
    dropoff_ghana_post_gps: Mapped[str | None] = mapped_column(String(16))
    dropoff_latitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    dropoff_longitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)

    # Package + prohibited-items attestation (letters/alcohol/medication/
    # dangerous/illegal banned; motorcycle limit 15 kg, design §1).
    package_category: Mapped[str] = mapped_column(String(30), nullable=False)
    package_description: Mapped[str] = mapped_column(String(480), nullable=False)
    package_weight_kg: Mapped[float] = mapped_column(Numeric(6, 2), nullable=False)
    package_size_band: Mapped[str] = mapped_column(String(10), nullable=False)
    declared_value_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    # Slice 8: optional declared-value protection (decision D4 (settled 2026-12-23)).
    protection_selected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    protection_fee_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    package_fragile: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    package_photo_key: Mapped[str | None] = mapped_column(String(512))
    attestation_version: Mapped[str] = mapped_column(String(40), nullable=False)
    attested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # Leave-at-door needs the sender's written instruction + consent; it
    # disables the PIN requirement explicitly, never silently (design §1).
    leave_at_door: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    leave_at_door_instruction: Mapped[str | None] = mapped_column(Text)
    leave_at_door_consented_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # Quote snapshot: distance estimate + pricing inputs actually used.
    straight_line_m: Mapped[int] = mapped_column(Integer, nullable=False)
    distance_m: Mapped[int] = mapped_column(Integer, nullable=False)
    distance_source: Mapped[str] = mapped_column(String(40), nullable=False)
    pricing_snapshot: Mapped[dict] = mapped_column(JSONVariant, nullable=False)
    delivery_fee_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    rider_earnings_estimate_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False
    )
    cod_amount_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    # Slice 7: cash-COD fee (decision D9 (settled 2026-12-23)); 0 for COD_MOMO/prepaid.
    cod_fee_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    total_collectable_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="GHS")
    payment_method: Mapped[str] = mapped_column(String(20), nullable=False)
    delivery_fee_payer: Mapped[str] = mapped_column(String(20), nullable=False)

    quoted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_order_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class CourierOrder(Base):
    __tablename__ = "courier_orders"
    __table_args__ = (
        CheckConstraint(
            f"payment_method IN ({_PAYMENT_LIST})",
            name="ck_courier_orders_payment_method",
        ),
        CheckConstraint(
            "payment_state IN ('AWAITING_PREPAYMENT', 'COD_DUE_ON_DELIVERY', "
            "'PAID', 'COLLECTED', 'REFUNDED')",
            name="ck_courier_orders_payment_state",
        ),
        CheckConstraint(
            "cod_amount_pesewas >= 0 AND delivery_fee_pesewas >= 0 "
            "AND total_collectable_pesewas >= 0",
            name="ck_courier_orders_amounts_nonnegative",
        ),
        CheckConstraint(
            "cancel_fee_state IN ('NONE', 'RECORDED_UNPAID', 'CHARGED', 'WAIVED')",
            name="ck_courier_orders_cancel_fee_state",
        ),
        CheckConstraint(
            "cancel_fee_pesewas >= 0",
            name="ck_courier_orders_cancel_fee_nonnegative",
        ),
        Index(
            "uq_courier_orders_customer_idempotency_key",
            "customer_user_id",
            "confirm_idempotency_key",
            unique=True,
            postgresql_where=text("confirm_idempotency_key IS NOT NULL"),
            sqlite_where=text("confirm_idempotency_key IS NOT NULL"),
        ),
        Index("ix_courier_orders_customer_created", "customer_user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    # Human reference, spoken-friendly (design §1).
    reference: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    customer_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    quote_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("courier_quotes.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False,
    )
    delivery_task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("delivery_tasks.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False,
    )
    # Status mirror of the delivery task for listing (design §1). Slice 3
    # sets it at confirm; later slices keep it in step with transitions.
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    payment_method: Mapped[str] = mapped_column(String(20), nullable=False)
    # Slice 7: prepaid orders wait in DRAFT_QUOTE for capture before
    # SEARCHING; COD amounts fall due on delivery.
    payment_state: Mapped[str] = mapped_column(String(30), nullable=False)
    delivery_fee_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    cod_amount_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    cod_fee_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    # Slice 8: protection snapshot copied from the quote at confirm.
    protection_selected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    protection_fee_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    total_collectable_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="GHS")

    # Codes are hashed at rest; plain values exist only in the confirm
    # response (sender) and the recipient SMS. PIN is generated for every
    # payment method, including COD cash (design §1 differentiator).
    pickup_code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    delivery_pin_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pickup_code_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    delivery_pin_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    # Slice 5: attempt caps lock the code; support unlocks (admin ops).
    pickup_code_locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    delivery_pin_locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    # Slice 5 records the D2 cancel-fee stage/amount; charging is slice 7.
    cancel_fee_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    cancel_fee_state: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="NONE"
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    codes_generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    pin_sms_enqueued: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # Sender-authenticated code reissue (migration 0015): rate-limit state.
    codes_reissue_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    codes_reissued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    confirm_idempotency_key: Mapped[str | None] = mapped_column(String(120))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
