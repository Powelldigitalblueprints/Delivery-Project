"""Web Push API schemas."""

from uuid import UUID

from pydantic import BaseModel, Field


class PushConfigResponse(BaseModel):
    enabled: bool
    # Public VAPID key (applicationServerKey); null when disabled.
    public_key: str | None = None
    # Native (FCM) channel: true only when FCM env is configured.
    # No credential material is ever exposed here.
    fcm_enabled: bool = False


class PushSubscriptionKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=255)
    auth: str = Field(min_length=1, max_length=255)


class PushSubscriptionCreate(BaseModel):
    """Shape of PushSubscription.toJSON() from the browser."""

    endpoint: str = Field(min_length=1, max_length=2048)
    keys: PushSubscriptionKeys


class PushSubscriptionResponse(BaseModel):
    id: UUID
    subscribed: bool = True


class PushUnsubscribeRequest(BaseModel):
    endpoint: str = Field(min_length=1, max_length=2048)


class PushUnsubscribeResponse(BaseModel):
    subscribed: bool = False
    removed: bool


class DeviceTokenCreate(BaseModel):
    token: str = Field(min_length=1, max_length=4096)
    platform: str = Field(min_length=1, max_length=16)


class DeviceTokenResponse(BaseModel):
    id: UUID
    registered: bool = True


class DeviceTokenDelete(BaseModel):
    token: str = Field(min_length=1, max_length=4096)


class DeviceTokenDeleteResponse(BaseModel):
    registered: bool = False
    removed: bool
