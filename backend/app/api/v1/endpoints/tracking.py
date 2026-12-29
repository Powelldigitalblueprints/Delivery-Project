"""Tracking endpoints: share link, sender view, WebSocket (slice 6).

Design §4/§6: ``WS /deliveries/{id}/track`` for sender/assigned
rider (bearer auth) or recipient (``?share_token=``), recipient
share-link polling at ``GET /track/{token}`` as the no-WebSocket
fallback, and sender polling + link rotate/revoke under
``/courier/orders/{id}/tracking[-link]``.

The socket polls the DB on the configured interval (default 5 s, the
design's location throttle) and pushes only on change; see
``app.modules.tracking.service`` for why Redis pub/sub is deferred.
Revoking a share link or unassigning the rider cuts live sockets on
the next poll.
"""

import asyncio
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.identity.dependencies import get_current_user, get_token_service
from app.modules.identity.models import User
from app.modules.storage import StorageProvider, get_storage_provider
from app.modules.tracking.schemas import (
    RecipientTrackingResponse,
    RiderContactResponse,
    SenderTrackingResponse,
    ShareLinkResponse,
)
from app.modules.tracking.service import (
    TrackingConfig,
    TrackingError,
    recipient_tracking,
    resolve_share_token,
    reveal_rider_contact,
    revoke_share_link_for_sender,
    rotate_share_link_for_sender,
    sender_tracking_for_order,
    tracking_for_task_viewer,
    tracking_url,
)

router = APIRouter(tags=["tracking"])
_bearer = HTTPBearer(auto_error=False)


def _config() -> TrackingConfig:
    return TrackingConfig.from_settings(get_settings())


def _storage() -> StorageProvider:
    # Fail-closed when unconfigured: rider photo_url stays null and
    # the card falls back to the initial avatar.
    return get_storage_provider(get_settings())


def _raise(error: TrackingError) -> HTTPException:
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "detail": str(error)},
    )


def optional_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User | None:
    """Bearer user when present and valid, else None (share-link path)."""
    if credentials is None:
        return None
    try:
        return get_current_user(credentials, db, get_token_service())
    except (HTTPException, RuntimeError):
        return None


@router.get("/track/{token}", response_model=RecipientTrackingResponse)
def get_shared_tracking(
    token: str, db: Session = Depends(get_db)
) -> RecipientTrackingResponse:
    """Recipient polling fallback; no account needed, minimal data."""
    try:
        _link, ctx = resolve_share_token(db, token)
        payload = recipient_tracking(db, ctx, config=_config(), storage=_storage())
    except TrackingError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()  # persist the access bookkeeping
    return payload


@router.get(
    "/courier/orders/{order_id}/tracking", response_model=SenderTrackingResponse
)
def get_sender_tracking(
    order_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SenderTrackingResponse:
    try:
        return sender_tracking_for_order(
            db,
            order_id=order_id,
            sender=current_user,
            config=_config(),
            storage=_storage(),
        )
    except TrackingError as error:
        raise _raise(error) from error


@router.post(
    "/courier/orders/{order_id}/rider-contact",
    response_model=RiderContactResponse,
)
def reveal_rider_contact_for_order(
    order_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RiderContactResponse:
    """Rider-card call reveal (D7): sender only, after assignment.

    The ContactReveal audit row is committed before the number is
    returned, so no reveal is ever unlogged. Before assignment and
    after a terminal state this is 409; non-owners get 404.
    """
    try:
        payload = reveal_rider_contact(
            db, order_id=order_id, sender=current_user
        )
    except TrackingError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()  # persist the reveal log before returning the number
    return payload


@router.post(
    "/courier/orders/{order_id}/tracking-link",
    response_model=ShareLinkResponse,
    status_code=status.HTTP_201_CREATED,
)
def rotate_tracking_link(
    order_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ShareLinkResponse:
    """Create/rotate the recipient link; old token dies immediately."""
    config = _config()
    try:
        link, token, ctx = rotate_share_link_for_sender(
            db, order_id=order_id, sender=current_user, config=config
        )
    except TrackingError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    return ShareLinkResponse(
        order_id=ctx.order.id,
        task_id=ctx.task.id,
        token=token,
        tracking_url=tracking_url(config, token),
        expires_at=link.expires_at,
        created_at=link.created_at,
    )


@router.delete("/courier/orders/{order_id}/tracking-link")
def revoke_tracking_link(
    order_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    try:
        revoked = revoke_share_link_for_sender(
            db, order_id=order_id, sender=current_user
        )
    except TrackingError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    return {"revoked": revoked}


def _ws_payload(
    db: Session,
    *,
    task_id: UUID,
    share_token: str | None,
    viewer: User | None,
    config: TrackingConfig,
    record_access: bool,
) -> dict:
    if share_token:
        _link, ctx = resolve_share_token(
            db, share_token, record_access=record_access
        )
        if ctx.task.id != task_id:
            raise TrackingError("Tracking not found")
        return recipient_tracking(
            db, ctx, config=config, storage=_storage()
        ).model_dump(mode="json")
    if viewer is None:
        raise TrackingError("Authentication required")
    return tracking_for_task_viewer(
        db, task_id=task_id, viewer=viewer, config=config, storage=_storage()
    ).model_dump(mode="json")


def _comparable(payload: dict) -> dict:
    """Payload minus fields that change every poll.

    Position age ticks every second and the rider photo presigned URL
    is re-signed every poll; neither is a real tracking change.
    """
    comparable = dict(payload)
    if comparable.get("position"):
        comparable["position"] = {
            key: value
            for key, value in comparable["position"].items()
            if key != "age_seconds"
        }
    if comparable.get("rider"):
        comparable["rider"] = {
            key: value
            for key, value in comparable["rider"].items()
            if key not in ("photo_url", "photo_url_expires_at")
        }
    return comparable


@router.websocket("/deliveries/{task_id}/track")
async def track_delivery(
    websocket: WebSocket,
    task_id: UUID,
    share_token: str | None = None,
    viewer: User | None = Depends(optional_current_user),
    db: Session = Depends(get_db),
) -> None:
    config = _config()
    try:
        payload = _ws_payload(
            db,
            task_id=task_id,
            share_token=share_token,
            viewer=viewer,
            config=config,
            record_access=True,
        )
    except TrackingError:
        db.rollback()
        await websocket.close(code=4404)
        return
    db.commit()
    await websocket.accept()
    poll_seconds = min(max(config.ws_poll_seconds, 0.05), 30.0)
    try:
        await websocket.send_json({"type": "snapshot", "data": payload})
        while not payload["is_terminal"]:
            await asyncio.sleep(poll_seconds)
            db.expire_all()
            try:
                fresh = _ws_payload(
                    db,
                    task_id=task_id,
                    share_token=share_token,
                    viewer=viewer,
                    config=config,
                    record_access=False,
                )
            except TrackingError:
                await websocket.close(code=4404)
                return
            if _comparable(fresh) == _comparable(payload):
                continue
            if fresh["status"] != payload["status"]:
                event_type = "status_changed"
            elif fresh["position"] != payload["position"]:
                event_type = "rider_location"
            else:
                event_type = "eta_updated"
            payload = fresh
            await websocket.send_json({"type": event_type, "data": payload})
        await websocket.close()
    except (WebSocketDisconnect, RuntimeError):
        return
