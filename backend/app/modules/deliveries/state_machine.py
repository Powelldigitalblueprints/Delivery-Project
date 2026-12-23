"""Delivery task state machine (design §2).

Pure definitions only: which transitions exist and which actor may trigger
them. Persistence, guards that need task data, compare-and-swap and
idempotency live in ``service.py``. Pricing, cancellation-fee, dispatch
timing and liability values (decisions D1-D10) are deliberately not encoded
here.
"""

from enum import StrEnum


class DeliveryStatus(StrEnum):
    DRAFT_QUOTE = "DRAFT_QUOTE"
    SEARCHING = "SEARCHING"
    ASSIGNED = "ASSIGNED"
    ARRIVING_PICKUP = "ARRIVING_PICKUP"
    PICKED_UP = "PICKED_UP"
    EN_ROUTE = "EN_ROUTE"
    ARRIVING_DROPOFF = "ARRIVING_DROPOFF"
    UNABLE_TO_DELIVER = "UNABLE_TO_DELIVER"
    RETURNING = "RETURNING"
    DELIVERED = "DELIVERED"
    RETURNED = "RETURNED"
    CANCELLED_BY_SENDER = "CANCELLED_BY_SENDER"
    CANCELLED_BY_RIDER = "CANCELLED_BY_RIDER"
    CANCELLED_BY_SYSTEM = "CANCELLED_BY_SYSTEM"
    EXPIRED_NO_RIDER = "EXPIRED_NO_RIDER"


class ActorType(StrEnum):
    SENDER = "SENDER"
    RIDER = "RIDER"
    MERCHANT = "MERCHANT"
    ADMIN = "ADMIN"
    SYSTEM = "SYSTEM"


TERMINAL_STATUSES = frozenset(
    {
        DeliveryStatus.DELIVERED,
        DeliveryStatus.RETURNED,
        DeliveryStatus.CANCELLED_BY_SENDER,
        DeliveryStatus.CANCELLED_BY_RIDER,
        DeliveryStatus.CANCELLED_BY_SYSTEM,
        DeliveryStatus.EXPIRED_NO_RIDER,
    }
)

# States in which the assigned rider is occupied: at most one such task per
# rider (README invariant, enforced by a partial unique index).
ACTIVE_ASSIGNMENT_STATUSES = frozenset(
    {
        DeliveryStatus.ASSIGNED,
        DeliveryStatus.ARRIVING_PICKUP,
        DeliveryStatus.PICKED_UP,
        DeliveryStatus.EN_ROUTE,
        DeliveryStatus.ARRIVING_DROPOFF,
        DeliveryStatus.UNABLE_TO_DELIVER,
        DeliveryStatus.RETURNING,
    }
)

# Sender may cancel only before pickup; after PICKED_UP the sender can only
# request a return (design §2).
PRE_PICKUP_STATUSES = frozenset(
    {
        DeliveryStatus.DRAFT_QUOTE,
        DeliveryStatus.SEARCHING,
        DeliveryStatus.ASSIGNED,
        DeliveryStatus.ARRIVING_PICKUP,
    }
)

# (from, to) -> actors allowed to trigger the transition.
# Rider pre-pickup cancel returns the task to SEARCHING for reassignment,
# except a package-invalid cancel, which ends in CANCELLED_BY_RIDER.
ALLOWED_TRANSITIONS: dict[tuple[DeliveryStatus, DeliveryStatus], frozenset[ActorType]] = {
    (DeliveryStatus.DRAFT_QUOTE, DeliveryStatus.SEARCHING): frozenset({ActorType.SENDER}),
    (DeliveryStatus.SEARCHING, DeliveryStatus.ASSIGNED): frozenset({ActorType.RIDER}),
    (DeliveryStatus.ASSIGNED, DeliveryStatus.ARRIVING_PICKUP): frozenset({ActorType.RIDER}),
    (DeliveryStatus.ARRIVING_PICKUP, DeliveryStatus.PICKED_UP): frozenset({ActorType.RIDER}),
    (DeliveryStatus.PICKED_UP, DeliveryStatus.EN_ROUTE): frozenset({ActorType.RIDER}),
    (DeliveryStatus.EN_ROUTE, DeliveryStatus.ARRIVING_DROPOFF): frozenset({ActorType.RIDER}),
    (DeliveryStatus.ARRIVING_DROPOFF, DeliveryStatus.DELIVERED): frozenset({ActorType.RIDER}),
    (DeliveryStatus.ARRIVING_DROPOFF, DeliveryStatus.UNABLE_TO_DELIVER): frozenset(
        {ActorType.RIDER}
    ),
    (DeliveryStatus.UNABLE_TO_DELIVER, DeliveryStatus.RETURNING): frozenset(
        {ActorType.SENDER, ActorType.SYSTEM}
    ),
    (DeliveryStatus.RETURNING, DeliveryStatus.RETURNED): frozenset({ActorType.RIDER}),
    (DeliveryStatus.SEARCHING, DeliveryStatus.EXPIRED_NO_RIDER): frozenset({ActorType.SYSTEM}),
    (DeliveryStatus.ASSIGNED, DeliveryStatus.SEARCHING): frozenset({ActorType.RIDER}),
    (DeliveryStatus.ARRIVING_PICKUP, DeliveryStatus.SEARCHING): frozenset({ActorType.RIDER}),
    (DeliveryStatus.ASSIGNED, DeliveryStatus.CANCELLED_BY_RIDER): frozenset({ActorType.RIDER}),
    (DeliveryStatus.ARRIVING_PICKUP, DeliveryStatus.CANCELLED_BY_RIDER): frozenset(
        {ActorType.RIDER}
    ),
}

for _status in PRE_PICKUP_STATUSES:
    ALLOWED_TRANSITIONS[(_status, DeliveryStatus.CANCELLED_BY_SENDER)] = frozenset(
        {ActorType.SENDER}
    )

for _status in DeliveryStatus:
    if _status not in TERMINAL_STATUSES:
        ALLOWED_TRANSITIONS[(_status, DeliveryStatus.CANCELLED_BY_SYSTEM)] = frozenset(
            {ActorType.ADMIN, ActorType.SYSTEM}
        )

# Slice 8 admin force transitions: support may drive these existing
# graph edges when a rider/sender cannot (dead app, suspension,
# handover), always with a reason and audit (admin ops service).
# Proof-bearing edges are deliberately absent: PICKED_UP (pickup code),
# DELIVERED (PIN / without-PIN exception) and RETURNED (return code)
# can never be forced, and terminal states have no outgoing edges.
_ADMIN_FORCEABLE = (
    (DeliveryStatus.DRAFT_QUOTE, DeliveryStatus.SEARCHING),
    (DeliveryStatus.SEARCHING, DeliveryStatus.ASSIGNED),
    (DeliveryStatus.SEARCHING, DeliveryStatus.EXPIRED_NO_RIDER),
    (DeliveryStatus.ASSIGNED, DeliveryStatus.ARRIVING_PICKUP),
    (DeliveryStatus.ASSIGNED, DeliveryStatus.SEARCHING),
    (DeliveryStatus.ARRIVING_PICKUP, DeliveryStatus.SEARCHING),
    (DeliveryStatus.PICKED_UP, DeliveryStatus.EN_ROUTE),
    (DeliveryStatus.EN_ROUTE, DeliveryStatus.ARRIVING_DROPOFF),
    (DeliveryStatus.ARRIVING_DROPOFF, DeliveryStatus.UNABLE_TO_DELIVER),
    (DeliveryStatus.UNABLE_TO_DELIVER, DeliveryStatus.RETURNING),
)
for _edge in _ADMIN_FORCEABLE:
    ALLOWED_TRANSITIONS[_edge] = ALLOWED_TRANSITIONS[_edge] | {ActorType.ADMIN}

# Edges an administrator may force (plus CANCELLED_BY_SYSTEM above).
ADMIN_FORCEABLE_TRANSITIONS = frozenset(_ADMIN_FORCEABLE) | frozenset(
    (_status, DeliveryStatus.CANCELLED_BY_SYSTEM)
    for _status in DeliveryStatus
    if _status not in TERMINAL_STATUSES
)

# Transitions that must carry a human-readable reason.
REASON_REQUIRED = frozenset(
    {
        DeliveryStatus.CANCELLED_BY_RIDER,
        DeliveryStatus.CANCELLED_BY_SYSTEM,
        DeliveryStatus.UNABLE_TO_DELIVER,
    }
)
