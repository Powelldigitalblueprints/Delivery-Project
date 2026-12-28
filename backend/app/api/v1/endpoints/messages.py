"""Canned messages + delivery rating endpoints (design §4/§6, slice 8).

Sender/assigned-rider only, resolved in the service; non-participants
see the same 404 as a missing delivery.
"""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.jobs.comms import (
    CommsError,
    caller_role,
    get_own_rating,
    rate_delivery,
    rider_rating_aggregate,
    send_canned_message,
    templates_for,
)
from app.modules.jobs.models import DeliveryRating

router = APIRouter(tags=["messages"])


class CannedTemplateResponse(BaseModel):
    key: str
    sender_role: str
    recipient_role: str
    text: str


class CannedMessageCreate(BaseModel):
    template_key: str = Field(min_length=1, max_length=60)


class CannedMessageResponse(BaseModel):
    id: UUID
    task_id: UUID
    template_key: str
    sender_role: str
    recipient_role: str
    created_at: datetime


class RatingCreate(BaseModel):
    stars: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)


class RatingResponse(BaseModel):
    id: UUID
    task_id: UUID
    order_id: UUID
    rider_id: UUID | None
    stars: int
    comment: str | None
    created_at: datetime
    # Rider aggregate after this rating (average None = no ratings).
    rider_rating_average: float | None = None
    rider_rating_count: int = 0


def _raise(error: CommsError) -> HTTPException:
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "detail": str(error)},
    )


@router.get(
    "/deliveries/{task_id}/canned-messages",
    response_model=list[CannedTemplateResponse],
)
def list_canned(
    task_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CannedTemplateResponse]:
    try:
        role, _task, _order, _quote = caller_role(
            db, task_id=task_id, user=current_user
        )
    except CommsError as error:
        db.rollback()
        raise _raise(error) from error
    return [
        CannedTemplateResponse(
            key=template.key,
            sender_role=template.sender_role,
            recipient_role=template.recipient_role,
            text=template.text,
        )
        for template in templates_for(role)
    ]


@router.post(
    "/deliveries/{task_id}/canned-messages",
    response_model=CannedMessageResponse,
    status_code=status.HTTP_201_CREATED,
)
def send_canned(
    task_id: UUID,
    payload: CannedMessageCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CannedMessageResponse:
    try:
        log = send_canned_message(
            db,
            task_id=task_id,
            user=current_user,
            template_key=payload.template_key,
            sms_encryption_key=get_settings().notification_encryption_key,
        )
    except CommsError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(log)
    return CannedMessageResponse(
        id=log.id,
        task_id=log.task_id,
        template_key=log.template_key,
        sender_role=log.sender_role,
        recipient_role=log.recipient_role,
        created_at=log.created_at,
    )


def _rating_response(db: Session, rating: DeliveryRating) -> RatingResponse:
    average, count = rider_rating_aggregate(db, rating.rider_id)
    return RatingResponse(
        id=rating.id,
        task_id=rating.task_id,
        order_id=rating.order_id,
        rider_id=rating.rider_id,
        stars=rating.stars,
        comment=rating.comment,
        created_at=rating.created_at,
        rider_rating_average=average,
        rider_rating_count=count,
    )


@router.get(
    "/deliveries/{task_id}/rating",
    response_model=RatingResponse | None,
)
def read_rating(
    task_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RatingResponse | None:
    """Sender's own rating for this delivery, or null if not rated."""
    try:
        rating = get_own_rating(db, task_id=task_id, user=current_user)
    except CommsError as error:
        db.rollback()
        raise _raise(error) from error
    return _rating_response(db, rating) if rating is not None else None


@router.post(
    "/deliveries/{task_id}/rating",
    response_model=RatingResponse,
)
def rate(
    task_id: UUID,
    payload: RatingCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RatingResponse:
    """Rate the rider 1-5 after DELIVERED; re-rating updates in place."""
    try:
        rating = rate_delivery(
            db,
            task_id=task_id,
            user=current_user,
            stars=payload.stars,
            comment=payload.comment,
        )
    except CommsError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(rating)
    return _rating_response(db, rating)
