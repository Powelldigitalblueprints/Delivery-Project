"""Admin customer list + report summary: permission and real aggregates."""

from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app
from app.modules.claims.models import Claim
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.customers.models import CustomerProfile
from app.modules.deliveries.models import DeliveryTask
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import Permission, Role, RolePermission, User, UserRole
from app.modules.merchants.models import Merchant
from app.modules.money.models import CodCollection, LedgerTransaction, PaymentIntent
from app.modules.riders.models import RiderProfile

NOW = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)
_seq = 0


@pytest.fixture()
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    tables = [
        User.__table__,
        Role.__table__,
        Permission.__table__,
        UserRole.__table__,
        RolePermission.__table__,
        CustomerProfile.__table__,
        RiderProfile.__table__,
        Merchant.__table__,
        DeliveryTask.__table__,
        CourierQuote.__table__,
        CourierOrder.__table__,
        LedgerTransaction.__table__,
        PaymentIntent.__table__,
        CodCollection.__table__,
        Claim.__table__,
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


def _user(db: Session, phone: str, email: str | None = None) -> User:
    user = User(
        id=uuid4(),
        phone_e164=phone,
        email=email,
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(user)
    db.commit()
    return user


def _grant(db: Session, user: User, *permission_keys: str) -> None:
    role = Role(id=uuid4(), key="admin", created_at=NOW)
    db.add(role)
    for key in permission_keys:
        permission = Permission(id=uuid4(), key=key, created_at=NOW)
        db.add(permission)
        db.add(RolePermission(id=uuid4(), role_id=role.id, permission_id=permission.id))
    db.add(UserRole(id=uuid4(), user_id=user.id, role_id=role.id, granted_at=NOW))
    db.commit()


def _order(
    db: Session,
    customer: User,
    *,
    status: str,
    payment_state: str,
    delivery_fee_pesewas: int,
    created_at: datetime,
) -> CourierOrder:
    global _seq
    _seq += 1
    quote = CourierQuote(
        id=uuid4(),
        customer_user_id=customer.id,
        status="CONFIRMED",
        sender_name="Ama Serwaa",
        sender_phone_e164=customer.phone_e164,
        recipient_name="Kojo Mensah",
        recipient_phone_e164="+233200000099",
        pickup_address_text="1 Oxford Street",
        pickup_area="Osu",
        pickup_city="Accra",
        pickup_latitude=5.556,
        pickup_longitude=-0.182,
        dropoff_address_text="2 Beach Road",
        dropoff_area="Labadi",
        dropoff_city="Accra",
        dropoff_latitude=5.564,
        dropoff_longitude=-0.143,
        package_category="PARCEL",
        package_description="Documents",
        package_weight_kg=1,
        package_size_band="SMALL",
        attestation_version="v1",
        attested_at=created_at,
        straight_line_m=4000,
        distance_m=5200,
        distance_source="HAVERSINE_ROAD_FACTOR",
        pricing_snapshot={},
        delivery_fee_pesewas=delivery_fee_pesewas,
        rider_earnings_estimate_pesewas=delivery_fee_pesewas,
        total_collectable_pesewas=delivery_fee_pesewas,
        payment_method="COD_CASH",
        delivery_fee_payer="SENDER",
        quoted_at=created_at,
        expires_at=created_at + timedelta(minutes=10),
        created_at=created_at,
        updated_at=created_at,
    )
    task = DeliveryTask(
        id=uuid4(),
        source_type="COURIER",
        status=status,
        created_at=created_at,
        updated_at=created_at,
    )
    order = CourierOrder(
        id=uuid4(),
        reference=f"PD-T{_seq:04d}",
        customer_user_id=customer.id,
        quote_id=quote.id,
        delivery_task_id=task.id,
        status=status,
        payment_method="COD_CASH",
        payment_state=payment_state,
        delivery_fee_pesewas=delivery_fee_pesewas,
        total_collectable_pesewas=delivery_fee_pesewas,
        pickup_code_hash="x" * 64,
        delivery_pin_hash="y" * 64,
        codes_generated_at=created_at,
        confirmed_at=created_at,
        created_at=created_at,
        updated_at=created_at,
    )
    db.add_all([quote, task, order])
    db.commit()
    return order


def _rider(db: Session, user: User, status: str) -> RiderProfile:
    rider = RiderProfile(
        id=uuid4(),
        user_id=user.id,
        first_name="Kojo",
        last_name="Mensah",
        date_of_birth=date(1995, 1, 1),
        emergency_contact_name="Ama Mensah",
        emergency_contact_phone_e164="+233200000001",
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(rider)
    db.commit()
    return rider


def _merchant(db: Session, owner: User, status: str) -> Merchant:
    merchant = Merchant(
        id=uuid4(),
        owner_user_id=owner.id,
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


def _seed(db: Session) -> dict:
    """Admin + ordering customer + idle customer + merchants/riders/claims/COD."""
    admin = _user(db, "+233200000010")
    _grant(db, admin, "deliveries.ops")
    ama = _user(db, "+233200000011", email="ama@example.com")
    db.add(
        CustomerProfile(
            user_id=ama.id,
            first_name="Ama",
            last_name="Serwaa",
            created_at=NOW,
            updated_at=NOW,
        )
    )
    db.commit()
    idle = _user(db, "+233200000012")
    delivered_cod = _order(
        db,
        ama,
        status="DELIVERED",
        payment_state="COLLECTED",
        delivery_fee_pesewas=1920,
        created_at=NOW - timedelta(days=2),
    )
    delivered_paid = _order(
        db,
        ama,
        status="DELIVERED",
        payment_state="PAID",
        delivery_fee_pesewas=1600,
        created_at=NOW - timedelta(days=1),
    )
    _order(
        db,
        ama,
        status="SEARCHING",
        payment_state="COD_DUE_ON_DELIVERY",
        delivery_fee_pesewas=2200,
        created_at=NOW,
    )
    rider = _rider(db, _user(db, "+233200000013"), "APPROVED")
    _rider(db, _user(db, "+233200000014"), "PENDING")
    _merchant(db, _user(db, "+233200000015"), "PENDING")
    _merchant(db, _user(db, "+233200000016"), "APPROVED")
    db.add(
        CodCollection(
            id=uuid4(),
            order_id=delivered_cod.id,
            task_id=delivered_cod.delivery_task_id,
            rider_id=rider.id,
            method="CASH",
            status="PARTIALLY_REMITTED",
            expected_goods_pesewas=15000,
            expected_fee_pesewas=1920,
            expected_cod_fee_pesewas=200,
            expected_total_pesewas=17120,
            collected_total_pesewas=17120,
            collected_goods_pesewas=15000,
            remitted_pesewas=10000,
            idempotency_key="cod-test-1",
            collected_at=NOW - timedelta(days=2),
            created_at=NOW - timedelta(days=2),
            updated_at=NOW - timedelta(days=2),
        )
    )
    for order, status in [(delivered_cod, "SUBMITTED"), (delivered_paid, "PAID")]:
        db.add(
            Claim(
                id=uuid4(),
                order_id=order.id,
                task_id=order.delivery_task_id,
                claimant_user_id=ama.id,
                claim_type="DAMAGE",
                status=status,
                description="Damaged parcel",
                claimed_amount_pesewas=10000,
                declared_value_pesewas=15000,
                cover_cap_pesewas=25000,
                delivery_fee_pesewas=order.delivery_fee_pesewas,
                evidence_photo_keys=["sample/evidence.jpg"],
                window_anchor_at=NOW - timedelta(days=2),
                claim_deadline_at=NOW + timedelta(days=1),
                submitted_at=NOW - timedelta(days=1),
                created_at=NOW - timedelta(days=1),
                updated_at=NOW - timedelta(days=1),
            )
        )
    db.commit()
    return {"admin": admin, "ama": ama, "idle": idle}


def _act_as(user: User) -> None:
    app.dependency_overrides[get_current_user] = lambda: user


def test_admin_customer_report_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/v1/admin/customers" in paths
    assert "/api/v1/admin/reports/summary" in paths


def test_customers_and_reports_require_deliveries_ops(
    db: Session, client: TestClient
) -> None:
    plain = _user(db, "+233200000020")
    _act_as(plain)
    assert client.get("/api/v1/admin/customers").status_code == 403
    assert client.get("/api/v1/admin/reports/summary").status_code == 403


def test_merchants_review_does_not_grant_customers_or_reports(
    db: Session, client: TestClient
) -> None:
    reviewer = _user(db, "+233200000021")
    _grant(db, reviewer, "merchants.review")
    _act_as(reviewer)
    assert client.get("/api/v1/admin/merchants").status_code == 200
    assert client.get("/api/v1/admin/customers").status_code == 403
    assert client.get("/api/v1/admin/reports/summary").status_code == 403


def test_customers_aggregates_search_and_limit(
    db: Session, client: TestClient
) -> None:
    seeded = _seed(db)
    _act_as(seeded["admin"])

    response = client.get("/api/v1/admin/customers")
    assert response.status_code == 200
    rows = response.json()
    # Most recent order first; users who never ordered still listed.
    assert rows[0]["id"] == str(seeded["ama"].id)
    assert rows[0]["first_name"] == "Ama"
    assert rows[0]["order_count"] == 3
    assert rows[0]["delivered_count"] == 2
    assert rows[0]["last_order_at"] is not None
    idle = next(r for r in rows if r["id"] == str(seeded["idle"].id))
    assert idle["order_count"] == 0
    assert idle["delivered_count"] == 0
    assert idle["last_order_at"] is None

    for term in ("serwaa", "AMA@EXAMPLE", "00000011"):
        found = client.get("/api/v1/admin/customers", params={"q": term}).json()
        assert [r["id"] for r in found] == [str(seeded["ama"].id)], term
    assert client.get("/api/v1/admin/customers", params={"q": "nobody"}).json() == []

    limited = client.get("/api/v1/admin/customers", params={"limit": 1}).json()
    assert [r["id"] for r in limited] == [str(seeded["ama"].id)]
    assert client.get("/api/v1/admin/customers", params={"limit": 101}).status_code == 422
    assert client.get("/api/v1/admin/customers", params={"limit": 0}).status_code == 422


def test_report_summary_aggregates(db: Session, client: TestClient) -> None:
    seeded = _seed(db)
    _act_as(seeded["admin"])

    response = client.get("/api/v1/admin/reports/summary")
    assert response.status_code == 200
    body = response.json()
    assert body["orders_total"] == 3
    assert body["orders_by_status"] == {"DELIVERED": 2, "SEARCHING": 1}
    assert body["orders_by_payment_state"] == {
        "COD_DUE_ON_DELIVERY": 1,
        "COLLECTED": 1,
        "PAID": 1,
    }
    assert body["delivered_count"] == 2
    assert body["delivery_fees_total_pesewas"] == 1920 + 1600 + 2200
    assert body["delivery_fees_delivered_pesewas"] == 1920 + 1600
    assert body["cod_collected_goods_pesewas"] == 15000
    assert body["cod_collected_total_pesewas"] == 17120
    assert body["cod_remitted_pesewas"] == 10000
    assert body["cod_outstanding_pesewas"] == 5000
    assert body["merchants_by_status"] == {"APPROVED": 1, "PENDING": 1}
    assert body["riders_by_status"] == {"APPROVED": 1, "PENDING": 1}
    # admin + ama + idle + 2 rider users + 2 merchant owners
    assert body["customers_count"] == 7
    assert body["claims_by_status"] == {"PAID": 1, "SUBMITTED": 1}


def test_report_summary_empty_database(db: Session, client: TestClient) -> None:
    admin = _user(db, "+233200000022")
    _grant(db, admin, "deliveries.ops")
    _act_as(admin)

    body = client.get("/api/v1/admin/reports/summary").json()
    assert body["orders_total"] == 0
    assert body["orders_by_status"] == {}
    assert body["delivery_fees_total_pesewas"] == 0
    assert body["cod_outstanding_pesewas"] == 0
    assert body["customers_count"] == 1
    assert body["claims_by_status"] == {}
