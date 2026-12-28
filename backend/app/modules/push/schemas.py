"""Web Push API schemas."""

from uuid import UUID

from pydantic import BaseModel, Field


class PushConfigResponse(BaseModel):
    enabled: bool
    # Public VAPID key (applicationServerKey); null when disabled.
    public_key: str | None = None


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
