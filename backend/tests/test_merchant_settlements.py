"""Merchant settlements, derived invoices and bulk quotes.

Ownership rule under test: orders have no merchant_id, so a merchant's
orders are CourierOrder.customer_user_id == merchant.owner_user_id —
another customer's COD collection / order must never appear.
"""

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.deliveries.models import DeliveryTask
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.merchants.models import Merchant
from app.modules.money.models import CodCollection
from app.modules.riders.models import RiderProfile

NOW = datetime(2026, 12, 28, tzinfo=UTC)


@pytest.fixture()
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    tables = [
        User.__table__,
        Merchant.__table__,
        RiderProfile.__table__,
        DeliveryTask.__table__,
        CourierQuote.__table__,
        CourierOrder.__table__,
        CodCollection.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def client(db: Session) -> Generator[TestClient, None, None]:
    def override_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = override_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _act_as(user: User) -> None:
    app.dependency_overrides[get_current_user] = lambda: user


def _user(db: Session, phone: str) -> User:
    user = User(id=uuid4(), phone_e164=phone, status="ACTIVE", created_at=NOW, updated_at=NOW)
    db.add(user)
    db.commit()
    return user


def _merchant(db: Session, user: User, status: str = "APPROVED") -> Merchant:
    merchant = Merchant(
        id=uuid4(),
        owner_user_id=user.id,
        legal_name="Accra Goods Ltd",
        display_name="Accra Goods",
        business_type="RETAIL",
        contact_phone_e164="+233200000002",
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(merchant)
    db.commit()
    return merchant


def _order(db: Session, owner: User, reference: str, **overrides) -> CourierOrder:
    values = {
        "id": uuid4(),
        "reference": reference,
        "customer_user_id": owner.id,
        "quote_id": uuid4(),
        "delivery_task_id": uuid4(),
        "status": "DELIVERED",
        "payment_method": "COD_CASH",
        "payment_state": "COLLECTED",
        "delivery_fee_pesewas": 2600,
        "cod_amount_pesewas": 15000,
        "cod_fee_pesewas": 200,
        "protection_selected": True,
        "protection_fee_pesewas": 600,
        "total_collectable_pesewas": 17800,
        "currency": "GHS",
        "pickup_code_hash": "x" * 64,
        "delivery_pin_hash": "y" * 64,
        "codes_generated_at": NOW,
        "confirmed_at": NOW,
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    order = CourierOrder(**values)
    db.add(order)
    db.commit()
    return order


def _collection(db: Session, order: CourierOrder, **overrides) -> CodCollection:
    values = {
        "id": uuid4(),
        "order_id": order.id,
        "task_id": order.delivery_task_id,
        "rider_id": uuid4(),
        "method": "CASH",
        "status": "PARTIALLY_REMITTED",
        "expected_goods_pesewas": 15000,
        "expected_fee_pesewas": 2600,
        "expected_cod_fee_pesewas": 200,
        "expected_total_pesewas": 17800,
        "collected_total_pesewas": 17800,
        "collected_goods_pesewas": 15000,
        "remitted_pesewas": 9000,
        "idempotency_key": f"cod-{order.reference}",
        "collected_at": NOW,
        "remit_due_at": NOW + timedelta(days=1),
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    collection = CodCollection(**values)
    db.add(collection)
    db.commit()
    return collection


def _quote_payload(**overrides) -> dict:
    payload = {
        "sender_name": "Accra Goods",
        "sender_phone": "0241234567",
        "recipient_name": "Kojo Boateng",
        "recipient_phone": "0207654321",
        "pickup": {
            "address_text": "12 Oxford Street",
            "area": "Osu",
            "city": "Accra",
            "latitude": 5.5560,
            "longitude": -0.1820,
        },
        "dropoff": {
            "address_text": "4 Beach Road",
            "area": "Labadi",
            "city": "Accra",
            "latitude": 5.5640,
            "longitude": -0.1430,
        },
        "package": {
            "category": "PARCEL",
            "description": "Box of goods",
            "weight_kg": 1.0,
            "size_band": "SMALL",
            "declared_value_pesewas": 0,
            "prohibited_items_attested": True,
            "attestation_version": "v1",
        },
        "payment_method": "COD_CASH",
        "cod_amount_pesewas": 15000,
    }
    payload.update(overrides)
    return payload


def test_settlements_only_own_orders_with_totals(db: Session, client: TestClient) -> None:
    owner = _user(db, "+233200000100")
    _merchant(db, owner)
    mine = _order(db, owner, "PD-MINE01")
    _collection(db, mine)
    other = _user(db, "+233200000101")
    theirs = _order(db, other, "PD-THEIR1")
    _collection(
        db,
        theirs,
        expected_goods_pesewas=99000,
        expected_total_pesewas=99000,
        collected_total_pesewas=99000,
        collected_goods_pesewas=99000,
        remitted_pesewas=0,
    )
    _act_as(owner)

    response = client.get("/api/v1/merchants/me/settlements")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["reference"] for item in body["items"]] == ["PD-MINE01"]
    row = body["items"][0]
    assert row["method"] == "CASH"
    assert row["status"] == "PARTIALLY_REMITTED"
    assert row["expected_goods_pesewas"] == 15000
    assert row["expected_total_pesewas"] == 17800
    assert row["collected_goods_pesewas"] == 15000
    assert row["collected_total_pesewas"] == 17800
    assert row["remitted_pesewas"] == 9000
    assert row["outstanding_pesewas"] == 6000
    assert row["collected_at"] is not None
    assert row["remit_due_at"] is not None
    assert body["totals"] == {
        "count": 1,
        "expected_goods_pesewas": 15000,
        "expected_total_pesewas": 17800,
        "collected_goods_pesewas": 15000,
        "collected_total_pesewas": 17800,
        "remitted_pesewas": 9000,
        "outstanding_pesewas": 6000,
    }


def test_settlements_require_merchant_profile(db: Session, client: TestClient) -> None:
    _act_as(_user(db, "+233200000102"))
    assert client.get("/api/v1/merchants/me/settlements").status_code == 404
    assert client.get("/api/v1/merchants/me/invoices").status_code == 404


def test_invoices_derived_rows_and_totals(db: Session, client: TestClient) -> None:
    owner = _user(db, "+233200000103")
    _merchant(db, owner)
    _order(db, owner, "PD-INV001")
    _order(
        db,
        owner,
        "PD-INV002",
        payment_method="MOMO_PREPAID",
        payment_state="PAID",
        delivery_fee_pesewas=1600,
        cod_amount_pesewas=0,
        cod_fee_pesewas=0,
        protection_selected=False,
        protection_fee_pesewas=0,
        total_collectable_pesewas=0,
        created_at=NOW + timedelta(hours=1),
    )
    other = _user(db, "+233200000104")
    _order(db, other, "PD-INV999", delivery_fee_pesewas=99900)
    _act_as(owner)

    response = client.get("/api/v1/merchants/me/invoices")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["derived"] is True
    assert {item["reference"] for item in body["items"]} == {"PD-INV001", "PD-INV002"}
    first = next(item for item in body["items"] if item["reference"] == "PD-INV001")
    assert first["total_fees_pesewas"] == 2600 + 600 + 200
    assert first["payment_method"] == "COD_CASH"
    assert first["payment_state"] == "COLLECTED"
    assert body["totals"] == {
        "count": 2,
        "delivery_fee_pesewas": 4200,
        "protection_fee_pesewas": 600,
        "cod_fee_pesewas": 200,
        "total_fees_pesewas": 5000,
    }


def test_bulk_quotes_approved_merchant_per_item_results(
    db: Session, client: TestClient
) -> None:
    owner = _user(db, "+233200000105")
    _merchant(db, owner, status="APPROVED")
    _act_as(owner)

    response = client.post(
        "/api/v1/merchants/me/bulk-quotes",
        json={
            "items": [
                _quote_payload(),
                # Bad recipient phone: per-item error, first quote survives.
                _quote_payload(recipient_phone="024123456"),
            ]
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["quoted_count"] == 1
    assert body["failed_count"] == 1
    assert body["items"][0]["ok"] is True
    assert body["items"][0]["quote"]["delivery_fee_pesewas"] > 0
    assert body["items"][0]["quote"]["cod_amount_pesewas"] == 15000
    assert body["items"][1]["ok"] is False
    assert body["items"][1]["error_code"] == "INVALID_PHONE"
    assert len(db.scalars(select(CourierQuote)).all()) == 1


def test_bulk_quotes_gate_and_limit(db: Session, client: TestClient) -> None:
    pending = _user(db, "+233200000106")
    _merchant(db, pending, status="PENDING")
    _act_as(pending)
    response = client.post(
        "/api/v1/merchants/me/bulk-quotes", json={"items": [_quote_payload()]}
    )
    assert response.status_code == 403

    approved = _user(db, "+233200000107")
    _merchant(db, approved, status="APPROVED")
    _act_as(approved)
    too_many = client.post(
        "/api/v1/merchants/me/bulk-quotes",
        json={"items": [_quote_payload() for _ in range(21)]},
    )
    assert too_many.status_code == 422
    empty = client.post("/api/v1/merchants/me/bulk-quotes", json={"items": []})
    assert empty.status_code == 422
    assert db.scalars(select(CourierQuote)).all() == []
