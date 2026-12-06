from datetime import date, datetime
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.db.models import (
    Customer,
    DatasetSnapshot,
    DatasetSnapshotStatus,
    Order,
    OrderItem,
    Product,
    ProductCategory,
    RfmCustomerMetric,
    RfmSnapshot,
    Seller,
    User,
    UserRole,
)
from app.modules.customers.service import CustomerService, _Metric


FINGERPRINT = "a" * 64


def seed_customer_data(db_session: Session) -> str:
    user = User(
        email="rfm@example.com",
        password_hash="test-password-hash",
        role=UserRole.ANALYST.value,
    )
    customers = [
        Customer(
            customer_id="customer-a-1",
            customer_unique_id="person-a",
            customer_zip_code_prefix=10000,
            customer_city="sao paulo",
            customer_state="SP",
        ),
        Customer(
            customer_id="customer-a-2",
            customer_unique_id="person-a",
            customer_zip_code_prefix=10000,
            customer_city="sao paulo",
            customer_state="SP",
        ),
        Customer(
            customer_id="customer-b",
            customer_unique_id="person-b",
            customer_zip_code_prefix=20000,
            customer_city="rio de janeiro",
            customer_state="RJ",
        ),
        Customer(
            customer_id="customer-c",
            customer_unique_id="person-c",
            customer_zip_code_prefix=30000,
            customer_city="curitiba",
            customer_state="PR",
        ),
        Customer(
            customer_id="customer-d",
            customer_unique_id="person-d",
            customer_zip_code_prefix=40000,
            customer_city="recife",
            customer_state="PE",
        ),
    ]
    category = ProductCategory(category_name="category")
    product = Product(product_id="product", product_category_name="category")
    seller = Seller(
        seller_id="seller",
        seller_zip_code_prefix=10000,
        seller_city="sao paulo",
        seller_state="SP",
    )
    order_specs = [
        ("a-1", "customer-a-1", "delivered", datetime(2024, 12, 5), "100.00"),
        ("a-2", "customer-a-2", "delivered", datetime(2024, 12, 10), "50.00"),
        ("b-prev", "customer-b", "delivered", datetime(2024, 11, 15), "40.00"),
        ("b-cur", "customer-b", "delivered", datetime(2024, 12, 20), "70.00"),
        ("c-prev", "customer-c", "delivered", datetime(2024, 11, 20), "30.00"),
        ("d-cancel", "customer-d", "canceled", datetime(2024, 12, 25), "999.00"),
    ]
    orders: list[Order] = []
    items: list[OrderItem] = []
    for order_id, customer_id, status, purchased, price in order_specs:
        orders.append(
            Order(
                order_id=order_id,
                customer_id=customer_id,
                order_status=status,
                order_purchase_timestamp=purchased,
                order_delivered_customer_date=(
                    purchased.replace(day=purchased.day + 1)
                    if status == "delivered"
                    else None
                ),
                order_estimated_delivery_date=purchased.replace(day=purchased.day + 2),
            )
        )
        items.append(
            OrderItem(
                order_id=order_id,
                order_item_id=1,
                product_id="product",
                seller_id="seller",
                shipping_limit_date=purchased,
                price=Decimal(price),
                freight_value=Decimal("5.00"),
            )
        )
    snapshot = DatasetSnapshot(
        fingerprint=FINGERPRINT,
        status=DatasetSnapshotStatus.READY.value,
        source_checksums={"fixture": "b" * 64},
        rules_version="daily-sales-test",
        quality_policy_version="quality-test",
        source_timezone="America/Sao_Paulo",
        maturity_days=30,
        source_min_date=date(2024, 1, 1),
        source_max_date=date(2025, 1, 30),
        mature_until=date(2024, 12, 31),
        quality_report={},
        completed_at=datetime(2025, 1, 31),
    )
    db_session.add_all(
        [user, category, product, seller, *customers, *orders, *items, snapshot]
    )
    db_session.commit()
    return create_access_token(user.id, user.role)


def test_rfm_snapshot_is_customer_unique_and_idempotent(
    client: TestClient, db_session: Session
) -> None:
    token = seed_customer_data(db_session)
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "dataset_fingerprint": FINGERPRINT,
        "as_of_date": "2024-12-31",
        "window_days": 30,
    }

    first = client.post("/api/v1/customers/rfm/snapshots", headers=headers, json=payload)
    duplicate = client.post(
        "/api/v1/customers/rfm/snapshots", headers=headers, json=payload
    )

    assert first.status_code == 201
    assert duplicate.status_code == 201
    body = first.json()
    assert duplicate.json()["id"] == body["id"]
    assert body["total"] == 2
    assert {item["customer_unique_id"] for item in body["items"]} == {
        "person-a",
        "person-b",
    }
    person_a = next(
        item for item in body["items"] if item["customer_unique_id"] == "person-a"
    )
    assert person_a["frequency"] == 2
    assert person_a["monetary"] == 150.0
    assert person_a["lifecycle"] == "new"
    assert all(
        1 <= item[score] <= 5
        for item in body["items"]
        for score in ("r_score", "f_score", "m_score")
    )
    assert body["cutoff_metadata"]["method"] == "stable_rank_quintile_v2"
    assert db_session.scalar(select(func.count()).select_from(RfmSnapshot)) == 1
    assert db_session.scalar(select(func.count()).select_from(RfmCustomerMetric)) == 2


def test_rfm_reports_previous_period_and_null_growth_for_zero_denominator(
    client: TestClient, db_session: Session
) -> None:
    token = seed_customer_data(db_session)
    response = client.post(
        "/api/v1/customers/rfm/snapshots",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "dataset_fingerprint": FINGERPRINT,
            "as_of_date": "2024-12-31",
            "window_days": 30,
        },
    )

    assert response.status_code == 201
    summary = response.json()["summary"]
    assert summary["current"] == {
        "date_from": "2024-12-02",
        "date_to": "2024-12-31",
        "customers": 2,
        "new_customers": 1,
        "returning_customers": 1,
    }
    assert summary["previous"] == {
        "date_from": "2024-11-02",
        "date_to": "2024-12-01",
        "customers": 2,
        "new_customers": 2,
        "returning_customers": 0,
    }
    assert summary["growth_percent"] == {
        "customers": 0.0,
        "new_customers": -50.0,
        "returning_customers": None,
    }


def test_rfm_history_pagination_and_validation(
    client: TestClient, db_session: Session
) -> None:
    token = seed_customer_data(db_session)
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "dataset_fingerprint": FINGERPRINT,
        "as_of_date": "2024-12-31",
        "window_days": 30,
    }
    created = client.post(
        "/api/v1/customers/rfm/snapshots", headers=headers, json=payload
    ).json()

    page = client.get(
        f"/api/v1/customers/rfm?snapshot_id={created['id']}&page=1&page_size=1",
        headers=headers,
    )
    history = client.get(
        f"/api/v1/customers/rfm/history?dataset_fingerprint={FINGERPRINT}",
        headers=headers,
    )
    immature = client.post(
        "/api/v1/customers/rfm/snapshots",
        headers=headers,
        json={**payload, "as_of_date": "2025-01-01"},
    )
    empty = client.post(
        "/api/v1/customers/rfm/snapshots",
        headers=headers,
        json={**payload, "as_of_date": "2024-01-30"},
    )

    assert page.status_code == 200
    assert page.json()["total"] == 2
    assert len(page.json()["items"]) == 1
    assert history.status_code == 200
    assert [item["id"] for item in history.json()] == [created["id"]]
    assert immature.status_code == 422
    assert immature.json()["error"]["code"] == "RFM_AS_OF_NOT_MATURE"
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "RFM_EMPTY_WINDOW"


def test_rfm_requires_authentication(client: TestClient) -> None:
    response = client.get("/api/v1/customers/rfm?snapshot_id=1")
    assert response.status_code == 401


def test_rfm_stable_rank_distributes_every_quintile(db_session: Session) -> None:
    metrics = [
        _Metric(
            customer_unique_id=f"person-{index:02d}",
            first_purchase_date=date(2024, 1, 1),
            last_purchase_date=date(2024, 12, 31),
            recency_days=index,
            frequency=index + 1,
            monetary=Decimal(index + 1),
            lifecycle="returning",
        )
        for index in range(10)
    ]

    CustomerService(db_session)._score(metrics)

    for field in ("r_score", "f_score", "m_score"):
        assert {score: sum(getattr(item, field) == score for item in metrics) for score in range(1, 6)} == {
            1: 2,
            2: 2,
            3: 2,
            4: 2,
            5: 2,
        }
