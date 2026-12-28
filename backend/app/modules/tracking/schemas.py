"""Tracking response schemas (design §4, §6; slice 6).

Exposure discipline: the recipient share-link view carries status,
dropoff area/city, rider first name + vehicle, live position only
while the delivery is active, and an ETA estimate. It never carries
phone numbers, street addresses, pickup details, package contents or
money. The sender view adds pickup/dropoff areas and proof type, but
still no rider phone (D7 reveal stays in the job flow, logged).
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class TrackingRider(BaseModel):
    first_name: str
    vehicle_type: str | None
    vehicle_colour: str | None
    vehicle_registration: str | None
    # Sender ratings aggregate; average None until first rating.
    rating_average: float | None = None
    rating_count: int = 0


class TrackingPosition(BaseModel):
    latitude: float
    longitude: float
    accuracy_m: int | None
    recorded_at: datetime
    # Seconds since the rider app last reported; clients must show a
    # "last updated" age instead of pretending the dot is live.
    age_seconds: int
    is_stale: bool


class TrackingPoint(BaseModel):
    latitude: float
    longitude: float


class TrackingTimelineEvent(BaseModel):
    status: str
    at: datetime


class RecipientTrackingResponse(BaseModel):
    # F2 gap closed: task_id lets the recipient open the WebSocket;
    # pickup/dropoff points let the map draw both pins. Still no
    # phone numbers, street addresses, package contents or money.
    task_id: UUID
    pickup: TrackingPoint
    dropoff: TrackingPoint
    reference: str
    status: str
    is_terminal: bool
    dropoff_area: str
    dropoff_city: str
    rider: TrackingRider | None
    position: TrackingPosition | None
    # Routed OSRM duration when routing is enabled and available
    # (eta_source=OSRM_ROAD), else the straight-line x road-factor
    # estimate at an assumed average speed, labelled
    # STRAIGHT_LINE_ESTIMATE. Null when it cannot be estimated
    # honestly (no rider, no fresh-enough position, terminal).
    eta_minutes: int | None
    eta_target: str | None  # PICKUP | DROPOFF | RETURN_PICKUP
    eta_source: str | None = None  # OSRM_ROAD | STRAIGHT_LINE_ESTIMATE
    eta_distance_m: int | None = None
    timeline: list[TrackingTimelineEvent]
    delivered_at: datetime | None
    updated_at: datetime


class SenderTrackingResponse(RecipientTrackingResponse):
    order_id: UUID
    pickup_area: str
    pickup_city: str
    proof_type: str | None
    share_link_expires_at: datetime | None


class ShareLinkResponse(BaseModel):
    order_id: UUID
    task_id: UUID
    # Plain token and URL are returned exactly once, at create/rotate.
    token: str
    tracking_url: str | None
    expires_at: datetime
    created_at: datetime
