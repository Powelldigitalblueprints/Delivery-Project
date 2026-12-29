"""Web Push subscription storage, event enqueue and outbox delivery.

Fail-closed: with any of VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY /
VAPID_SUBJECT unset, ``push_configured`` is False, the subscribe
endpoint answers 503, event helpers enqueue nothing and the worker
loop is not started. Nothing here invents keys or falls back to a
default subject.

Callers own the transaction for enqueue (flush, never commit), exactly
like the SMS outbox. ``deliver_one_push`` owns its claim transaction,
exactly like ``deliver_one_notification``.
"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import urlparse
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.push.fcm import FcmSendError
from app.modules.push.keys import b64url_decode, normalise_private_key_for_pywebpush
from app.modules.push.models import DeviceToken, PushOutbox, PushSubscription

# One user, many devices — but not unbounded (abuse / stale browsers).
MAX_SUBSCRIPTIONS_PER_USER = 10
# Push-service hosts the worker will POST to. The endpoint is
# user-supplied, so this allowlist is the SSRF guard: a subscription
# can never point the worker at an internal address. Extend here if a
# real browser's push service is missing (log shows the host only).
_ALLOWED_ENDPOINT_SUFFIXES = (
    "fcm.googleapis.com",
    ".push.services.mozilla.com",
    "web.push.apple.com",
    ".notify.windows.com",
)
_PERMANENT_FAILURE_STATUSES = {400, 401, 403, 404, 410}
_GONE_STATUSES = {404, 410}


class PushError(Exception):
    code = "PUSH_ERROR"
    status_code = 422


class PushNotConfigured(PushError):
    code = "PUSH_NOT_CONFIGURED"
    status_code = 503


class InvalidSubscription(PushError):
    code = "INVALID_PUSH_SUBSCRIPTION"
    status_code = 422


class SubscriptionLimit(PushError):
    code = "PUSH_SUBSCRIPTION_LIMIT"
    status_code = 409


class PushSendError(Exception):
    """One send attempt failed; ``status_code`` is the push service's."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class PushSender(Protocol):
    def send(
        self,
        *,
        subscription_info: dict,
        payload: str,
        ttl_seconds: int,
        urgency: str,
        topic: str,
    ) -> None:
        """Send one push or raise PushSendError."""


def push_configured(settings) -> bool:
    return bool(
        settings.vapid_public_key
        and settings.vapid_private_key
        and settings.vapid_subject
    )


def endpoint_hash(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


def validate_endpoint(endpoint: str) -> str:
    value = endpoint.strip()
    if len(value) > 2048:
        raise InvalidSubscription("Push endpoint is too long")
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or parsed.username or parsed.password:
        raise InvalidSubscription("Push endpoint must be an https URL")
    if not any(
        host == suffix or host.endswith(suffix)
        for suffix in _ALLOWED_ENDPOINT_SUFFIXES
    ):
        raise InvalidSubscription(
            "Push endpoint host is not a recognised push service"
        )
    return value


def validate_subscription_keys(p256dh: str, auth: str) -> tuple[str, str]:
    try:
        p256dh_raw = b64url_decode(p256dh)
        auth_raw = b64url_decode(auth)
    except ValueError as exc:
        raise InvalidSubscription("Subscription keys must be base64url") from exc
    if len(p256dh_raw) != 65 or p256dh_raw[0] != 0x04:
        raise InvalidSubscription("Subscription p256dh key is invalid")
    if len(auth_raw) < 16:
        raise InvalidSubscription("Subscription auth secret is invalid")
    return p256dh.strip(), auth.strip()


def upsert_subscription(
    db: Session,
    *,
    user_id: UUID,
    endpoint: str,
    p256dh: str,
    auth: str,
    user_agent: str | None = None,
    now: datetime | None = None,
) -> PushSubscription:
    """Store/refresh one device subscription for the signed-in user.

    The endpoint is the device identity: if another user signed in on
    the same browser, the device moves to the current user (the old
    user stops receiving pushes on a device they no longer hold).
    """
    now = now or datetime.now(UTC)
    endpoint = validate_endpoint(endpoint)
    p256dh, auth = validate_subscription_keys(p256dh, auth)
    digest = endpoint_hash(endpoint)
    existing = db.scalar(
        select(PushSubscription).where(PushSubscription.endpoint_hash == digest)
    )
    if existing is not None:
        existing.user_id = user_id
        existing.endpoint = endpoint
        existing.p256dh = p256dh
        existing.auth = auth
        existing.user_agent = (user_agent or "")[:512] or existing.user_agent
        existing.last_seen_at = now
        existing.updated_at = now
        db.flush()
        return existing
    owned = db.scalars(
        select(PushSubscription.id).where(PushSubscription.user_id == user_id)
    ).all()
    if len(owned) >= MAX_SUBSCRIPTIONS_PER_USER:
        raise SubscriptionLimit(
            "Too many subscribed devices; turn notifications off on an "
            "old device first"
        )
    subscription = PushSubscription(
        id=uuid4(),
        user_id=user_id,
        endpoint=endpoint,
        endpoint_hash=digest,
        p256dh=p256dh,
        auth=auth,
        user_agent=(user_agent or "")[:512] or None,
        created_at=now,
        updated_at=now,
        last_seen_at=now,
    )
    try:
        with db.begin_nested():
            db.add(subscription)
            db.flush()
    except IntegrityError:
        # Concurrent subscribe of the same device won; refresh that row.
        winner = db.scalar(
            select(PushSubscription).where(PushSubscription.endpoint_hash == digest)
        )
        if winner is None:
            raise
        winner.user_id = user_id
        winner.p256dh = p256dh
        winner.auth = auth
        winner.last_seen_at = now
        winner.updated_at = now
        db.flush()
        return winner
    return subscription


def delete_subscription(db: Session, *, user_id: UUID, endpoint: str) -> bool:
    """Remove this user's device subscription. Idempotent."""
    subscription = db.scalar(
        select(PushSubscription).where(
            PushSubscription.endpoint_hash == endpoint_hash(endpoint.strip()),
            PushSubscription.user_id == user_id,
        )
    )
    if subscription is None:
        return False
    db.delete(subscription)
    db.flush()
    return True


def enqueue_push_for_user(
    db: Session,
    *,
    user_id: UUID,
    event_type: str,
    entity_id: UUID,
    title: str,
    body: str,
    url: str,
    ttl_seconds: int,
    urgency: str = "normal",
    now: datetime | None = None,
    web: bool = True,
    fcm: bool = False,
) -> int:
    """Queue one push per subscribed device. Returns rows queued.

    Dedupe key makes replays (idempotent accept/complete, sweep
    re-runs) queue at most one push per device per event. ``web`` /
    ``fcm`` are the caller's configured-channel gates: a channel
    whose credentials are unset enqueues nothing and its table is
    not even read, so unconfigured deploys behave exactly as before.
    """
    now = now or datetime.now(UTC)
    payload = json.dumps(
        {
            "title": title,
            "body": body,
            "url": url,
            "tag": f"{event_type.lower()}-{entity_id}",
            "event_type": event_type,
        },
        separators=(",", ":"),
    )
    targets: list[tuple[str, UUID]] = []
    if web:
        targets += [
            ("web", row_id)
            for row_id in db.scalars(
                select(PushSubscription.id).where(
                    PushSubscription.user_id == user_id
                )
            ).all()
        ]
    if fcm:
        targets += [
            ("fcm", row_id)
            for row_id in db.scalars(
                select(DeviceToken.id).where(DeviceToken.user_id == user_id)
            ).all()
        ]
    queued = 0
    for channel, device_id in targets:
        row = PushOutbox(
            id=uuid4(),
            subscription_id=device_id if channel == "web" else None,
            device_token_id=device_id if channel == "fcm" else None,
            user_id=user_id,
            event_type=event_type,
            dedupe_key=(
                f"{event_type}:{entity_id}:{device_id}"
                if channel == "web"
                else f"{event_type}:{entity_id}:fcm:{device_id}"
            ),
            payload=payload,
            urgency=urgency,
            ttl_seconds=max(0, ttl_seconds),
            status="PENDING",
            available_at=now,
            expires_at=now + timedelta(seconds=max(0, ttl_seconds)),
            created_at=now,
            updated_at=now,
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
            queued += 1
        except IntegrityError:
            continue  # already queued for this device/event
    return queued


def notify_rider_offer(
    db: Session,
    *,
    rider_user_id: UUID,
    offer_id: UUID,
    offer_expires_at: datetime,
    now: datetime | None = None,
    web: bool = True,
    fcm: bool = False,
) -> int:
    now = now or datetime.now(UTC)
    expires = offer_expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    ttl = max(0, int((expires - now).total_seconds()))
    if ttl == 0:
        return 0
    return enqueue_push_for_user(
        db,
        user_id=rider_user_id,
        event_type="RIDER_OFFER",
        entity_id=offer_id,
        title="New YenkoPa delivery offer",
        body="A delivery is waiting. Open YenkoPa now to accept or decline.",
        url="/rider?tab=offers",
        ttl_seconds=ttl,
        urgency="high",
        now=now,
        web=web,
        fcm=fcm,
    )


def notify_sender_assigned(
    db: Session,
    *,
    sender_user_id: UUID,
    task_id: UUID,
    reference: str,
    order_id: UUID,
    now: datetime | None = None,
    web: bool = True,
    fcm: bool = False,
) -> int:
    return enqueue_push_for_user(
        db,
        user_id=sender_user_id,
        event_type="RIDER_ASSIGNED",
        entity_id=task_id,
        title="Rider assigned",
        body=f"A rider is heading to pickup for {reference}.",
        url=f"/orders/{order_id}/track",
        ttl_seconds=4 * 3600,
        urgency="high",
        now=now,
        web=web,
        fcm=fcm,
    )


def notify_sender_delivered(
    db: Session,
    *,
    sender_user_id: UUID,
    task_id: UUID,
    reference: str,
    order_id: UUID,
    now: datetime | None = None,
    web: bool = True,
    fcm: bool = False,
) -> int:
    return enqueue_push_for_user(
        db,
        user_id=sender_user_id,
        event_type="DELIVERED",
        entity_id=task_id,
        title="Delivered",
        body=f"Package {reference} has been delivered.",
        url=f"/orders/{order_id}/track",
        ttl_seconds=24 * 3600,
        urgency="normal",
        now=now,
        web=web,
        fcm=fcm,
    )


class PyWebPushSender:
    """pywebpush adapter. Imported lazily so unconfigured deploys and
    unit tests never need the push stack until a send is attempted."""

    def __init__(self, settings, timeout_seconds: float = 10.0) -> None:
        if not push_configured(settings):
            raise PushNotConfigured("Web Push is not configured")
        self._private_key = normalise_private_key_for_pywebpush(
            settings.vapid_private_key
        )
        self._subject = settings.vapid_subject
        self._timeout = timeout_seconds

    def send(
        self,
        *,
        subscription_info: dict,
        payload: str,
        ttl_seconds: int,
        urgency: str,
        topic: str,
    ) -> None:
        from pywebpush import WebPushException, webpush

        try:
            webpush(
                subscription_info=subscription_info,
                data=payload,
                vapid_private_key=self._private_key,
                # Fresh dict per call: pywebpush mutates claims (aud/exp).
                vapid_claims={"sub": self._subject},
                ttl=ttl_seconds,
                headers={"Urgency": urgency, "Topic": topic[:32]},
                timeout=self._timeout,
            )
        except WebPushException as exc:
            status = getattr(exc, "status_code", None)
            if status is None and getattr(exc, "response", None) is not None:
                status = exc.response.status_code
            raise PushSendError(
                f"Push service rejected the message ({status})",
                status_code=status,
            ) from exc
        except Exception as exc:  # network, DNS, malformed endpoint, ...
            raise PushSendError(type(exc).__name__) from exc


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:  # SQLite drops tzinfo
        return value.replace(tzinfo=UTC)
    return value


def _fail_delivery(
    db: Session,
    item: PushOutbox,
    *,
    current: datetime,
    error_label: str,
    permanent: bool,
    prune=None,
) -> bool:
    """Record one failed attempt: prune dead device, fail permanent
    errors, otherwise back off until expiry. Always returns True
    (the row was processed)."""
    db.refresh(item)
    item.attempts += 1
    item.last_error = error_label[:500]
    item.locked_at = None
    item.updated_at = datetime.now(UTC)
    if prune is not None:
        item.status = "FAILED"
        prune_id = prune.id
        prune_model = type(prune)
        db.commit()
        stale = db.get(prune_model, prune_id)
        if stale is not None:
            db.delete(stale)
            db.commit()
        return True
    if permanent or item.attempts >= item.max_attempts:
        item.status = "FAILED"
    else:
        item.status = "PENDING"
        backoff = min(3600, 30 * (2 ** (item.attempts - 1)))
        item.available_at = current + timedelta(seconds=backoff)
        if _aware(item.available_at) >= _aware(item.expires_at):
            item.status = "EXPIRED"
    db.commit()
    return True


def deliver_one_push(
    db: Session,
    *,
    sender: PushSender | None = None,
    fcm_sender=None,
    now: datetime | None = None,
    stale_after_seconds: int = 300,
) -> bool:
    """Claim and send one queued push (web or FCM). True when a row
    was processed. A row whose channel sender is None (credentials
    removed after enqueue) fails closed as FAILED — never sent,
    never crash-looping the worker."""
    current = _aware(now) or datetime.now(UTC)
    # Expired rows (e.g. an offer nobody could receive in time) are
    # closed, never sent late. synchronize_session="fetch": the
    # default "evaluate" compares the WHERE clause in Python against
    # identity-map rows, whose datetimes SQLite returns naive, and
    # raises against the aware ``current``; "fetch" evaluates in the
    # database and still keeps the session in sync.
    db.execute(
        update(PushOutbox)
        .where(
            PushOutbox.status == "PENDING",
            PushOutbox.expires_at <= current,
        )
        .values(status="EXPIRED", updated_at=current),
        execution_options={"synchronize_session": "fetch"},
    )
    db.commit()

    stale_before = current - timedelta(seconds=stale_after_seconds)
    item = (
        db.query(PushOutbox)
        .filter(
            ((PushOutbox.status == "PENDING") & (PushOutbox.available_at <= current))
            | (
                (PushOutbox.status == "PROCESSING")
                & (PushOutbox.locked_at < stale_before)
            )
        )
        .order_by(PushOutbox.created_at)
        .with_for_update(skip_locked=True)
        .first()
    )
    if item is None:
        return False

    item.status = "PROCESSING"
    item.locked_at = current
    item.updated_at = current
    db.commit()

    remaining_ttl = max(
        0, int((_aware(item.expires_at) - current).total_seconds())
    )
    ttl = min(item.ttl_seconds, remaining_ttl)

    if item.device_token_id is not None:
        device = db.get(DeviceToken, item.device_token_id)
        if device is None:
            return _fail_delivery(
                db, item, current=current,
                error_label="DeviceTokenGone", permanent=True,
            )
        if fcm_sender is None:
            return _fail_delivery(
                db, item, current=current,
                error_label="FcmNotConfigured", permanent=True,
            )
        try:
            payload = json.loads(item.payload)
        except ValueError:
            payload = {}
        try:
            fcm_sender.send(
                token=device.token,
                title=str(payload.get("title") or "YenkoPa"),
                body=str(payload.get("body") or ""),
                data={
                    "url": str(payload.get("url") or "/"),
                    "event_type": str(payload.get("event_type") or item.event_type),
                    "tag": str(payload.get("tag") or ""),
                },
                ttl_seconds=ttl,
                urgency=item.urgency,
            )
        except FcmSendError as exc:
            label = (
                f"FcmSendError:{exc.error_code or exc.status_code}"
                if (exc.error_code or exc.status_code)
                else "FcmSendError"
            )
            return _fail_delivery(
                db, item, current=current, error_label=label,
                permanent=exc.status_code in _PERMANENT_FAILURE_STATUSES
                or exc.error_code in ("INVALID_ARGUMENT", "SENDER_ID_MISMATCH"),
                prune=device if exc.unregistered else None,
            )
        except Exception as exc:  # sender bug must not kill the worker
            return _fail_delivery(
                db, item, current=current,
                error_label=f"FcmSendError:{type(exc).__name__}",
                permanent=False,
            )
        db.refresh(item)
        item.status = "SENT"
        item.sent_at = datetime.now(UTC)
        item.locked_at = None
        item.last_error = None
        item.updated_at = item.sent_at
        device.last_seen_at = item.sent_at
        db.commit()
        return True

    subscription = (
        db.get(PushSubscription, item.subscription_id)
        if item.subscription_id is not None
        else None
    )
    if subscription is None:
        return _fail_delivery(
            db, item, current=current,
            error_label="SubscriptionGone", permanent=True,
        )
    if sender is None:
        return _fail_delivery(
            db, item, current=current,
            error_label="PushNotConfigured", permanent=True,
        )
    try:
        sender.send(
            subscription_info={
                "endpoint": subscription.endpoint,
                "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
            },
            payload=item.payload,
            ttl_seconds=ttl,
            urgency=item.urgency,
            topic=hashlib.sha256(item.dedupe_key.encode("utf-8")).hexdigest()[:32],
        )
    except PushSendError as exc:
        label = (
            f"PushSendError:{exc.status_code}"
            if exc.status_code else "PushSendError"
        )
        return _fail_delivery(
            db, item, current=current, error_label=label,
            permanent=exc.status_code in _PERMANENT_FAILURE_STATUSES,
            # Browser unsubscribed / endpoint dead: prune the device.
            prune=subscription if exc.status_code in _GONE_STATUSES else None,
        )

    db.refresh(item)
    item.status = "SENT"
    item.sent_at = datetime.now(UTC)
    item.locked_at = None
    item.last_error = None
    item.updated_at = item.sent_at
    subscription.last_seen_at = item.sent_at
    db.commit()
    return True
