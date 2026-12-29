"""Push opt-in endpoints: Web Push + native FCM (signed-in only).

GET  /push/config         -> {enabled, public_key} for subscribe()
PUT  /push/subscriptions  -> upsert this browser/device (idempotent)
DELETE /push/subscriptions -> remove this browser/device (idempotent)

Fail-closed: until Abdul sets the VAPID env vars, config reports
enabled=false and subscribing answers 503 PUSH_NOT_CONFIGURED.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.push.fcm import (
    FcmError,
    delete_device_token,
    fcm_configured,
    upsert_device_token,
)
from app.modules.push.schemas import (
    DeviceTokenCreate,
    DeviceTokenDelete,
    DeviceTokenDeleteResponse,
    DeviceTokenResponse,
    PushConfigResponse,
    PushSubscriptionCreate,
    PushSubscriptionResponse,
    PushUnsubscribeRequest,
    PushUnsubscribeResponse,
)
from app.modules.push.service import (
    PushError,
    delete_subscription,
    push_configured,
    upsert_subscription,
)

router = APIRouter(prefix="/push", tags=["push"])


def _settings() -> Settings:
    return get_settings()


def _raise(error: PushError) -> HTTPException:
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "detail": str(error)},
    )


@router.get("/config", response_model=PushConfigResponse)
def push_config(
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(_settings),
) -> PushConfigResponse:
    _ = current_user  # opt-in surface is signed-in only
    enabled = push_configured(settings)
    return PushConfigResponse(
        enabled=enabled,
        public_key=settings.vapid_public_key if enabled else None,
        fcm_enabled=fcm_configured(settings),
    )


@router.put("/subscriptions", response_model=PushSubscriptionResponse)
def subscribe(
    payload: PushSubscriptionCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(_settings),
) -> PushSubscriptionResponse:
    if not push_configured(settings):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "PUSH_NOT_CONFIGURED",
                "detail": "Push notifications are not configured yet",
            },
        )
    try:
        subscription = upsert_subscription(
            db,
            user_id=current_user.id,
            endpoint=payload.endpoint,
            p256dh=payload.keys.p256dh,
            auth=payload.keys.auth,
            user_agent=request.headers.get("user-agent"),
        )
    except PushError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    return PushSubscriptionResponse(id=subscription.id, subscribed=True)


@router.delete("/subscriptions", response_model=PushUnsubscribeResponse)
def unsubscribe(
    payload: PushUnsubscribeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PushUnsubscribeResponse:
    # Allowed even when VAPID is unconfigured: turning off must always work.
    removed = delete_subscription(
        db, user_id=current_user.id, endpoint=payload.endpoint
    )
    db.commit()
    return PushUnsubscribeResponse(subscribed=False, removed=removed)


@router.put("/device-tokens", response_model=DeviceTokenResponse)
def register_device_token(
    payload: DeviceTokenCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(_settings),
) -> DeviceTokenResponse:
    # Fail-closed: until Abdul sets the FCM env vars, native push is
    # honestly not-configured and no token is stored.
    if not fcm_configured(settings):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "FCM_NOT_CONFIGURED",
                "detail": "Native push notifications are not configured yet",
            },
        )
    try:
        row = upsert_device_token(
            db,
            user_id=current_user.id,
            token=payload.token,
            platform=payload.platform,
        )
    except FcmError as error:
        db.rollback()
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "detail": str(error)},
        ) from error
    db.commit()
    return DeviceTokenResponse(id=row.id, registered=True)


@router.delete("/device-tokens", response_model=DeviceTokenDeleteResponse)
def unregister_device_token(
    payload: DeviceTokenDelete,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DeviceTokenDeleteResponse:
    # Allowed even when FCM is unconfigured: turning off (and logout
    # revocation) must always work.
    removed = delete_device_token(db, user_id=current_user.id, token=payload.token)
    db.commit()
    return DeviceTokenDeleteResponse(registered=False, removed=removed)
