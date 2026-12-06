from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    Customer,
    DatasetSnapshot,
    DatasetSnapshotStatus,
    Order,
    OrderItem,
    RfmCustomerMetric,
    RfmSnapshot,
)


class CustomerRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def ready_dataset(self, fingerprint: str) -> DatasetSnapshot | None:
        return self.session.scalar(
            select(DatasetSnapshot).where(
                DatasetSnapshot.fingerprint == fingerprint,
                DatasetSnapshot.status == DatasetSnapshotStatus.READY.value,
            )
        )

    def snapshot_by_key(self, snapshot_key: str) -> RfmSnapshot | None:
        return self.session.scalar(
            select(RfmSnapshot).where(RfmSnapshot.snapshot_key == snapshot_key)
        )

    def snapshot(self, snapshot_id: int) -> RfmSnapshot | None:
        return self.session.get(RfmSnapshot, snapshot_id)

    def history(self, fingerprint: str, limit: int) -> list[RfmSnapshot]:
        return list(
            self.session.scalars(
                select(RfmSnapshot)
                .where(RfmSnapshot.dataset_fingerprint == fingerprint)
                .order_by(RfmSnapshot.created_at.desc(), RfmSnapshot.id.desc())
                .limit(limit)
            )
        )

    def order_values(
        self, date_from: date, date_to: date
    ) -> list[tuple[str, str, date, Decimal]]:
        start = datetime.combine(date_from, time.min)
        end = datetime.combine(date_to + timedelta(days=1), time.min)
        rows = self.session.execute(
            select(
                Customer.customer_unique_id,
                Order.order_id,
                Order.order_purchase_timestamp,
                func.sum(OrderItem.price),
            )
            .join(Customer, Customer.customer_id == Order.customer_id)
            .join(OrderItem, OrderItem.order_id == Order.order_id)
            .where(
                Order.order_status == "delivered",
                Order.order_delivered_customer_date.is_not(None),
                Order.order_delivered_customer_date
                >= Order.order_purchase_timestamp,
                Order.order_purchase_timestamp >= start,
                Order.order_purchase_timestamp < end,
            )
            .group_by(
                Customer.customer_unique_id,
                Order.order_id,
                Order.order_purchase_timestamp,
            )
            .order_by(Order.order_purchase_timestamp, Order.order_id)
        ).all()
        return [
            (row[0], row[1], row[2].date(), Decimal(row[3])) for row in rows
        ]

    def first_purchase_dates(
        self, customer_ids: set[str], as_of_date: date
    ) -> dict[str, date]:
        if not customer_ids:
            return {}
        end = datetime.combine(as_of_date + timedelta(days=1), time.min)
        rows = self.session.execute(
            select(
                Customer.customer_unique_id,
                func.min(Order.order_purchase_timestamp),
            )
            .join(Customer, Customer.customer_id == Order.customer_id)
            .join(OrderItem, OrderItem.order_id == Order.order_id)
            .where(
                Customer.customer_unique_id.in_(customer_ids),
                Order.order_status == "delivered",
                Order.order_delivered_customer_date.is_not(None),
                Order.order_delivered_customer_date
                >= Order.order_purchase_timestamp,
                Order.order_purchase_timestamp < end,
            )
            .group_by(Customer.customer_unique_id)
        ).all()
        return {row[0]: row[1].date() for row in rows}

    def page_metrics(
        self, snapshot_id: int, page: int, page_size: int
    ) -> tuple[list[RfmCustomerMetric], int]:
        where = RfmCustomerMetric.rfm_snapshot_id == snapshot_id
        total = int(
            self.session.scalar(
                select(func.count()).select_from(RfmCustomerMetric).where(where)
            )
            or 0
        )
        items = list(
            self.session.scalars(
                select(RfmCustomerMetric)
                .where(where)
                .order_by(
                    RfmCustomerMetric.monetary.desc(),
                    RfmCustomerMetric.customer_unique_id,
                )
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        return items, total

    def segment_distribution(
        self, snapshot_id: int
    ) -> list[tuple[str, int, Decimal]]:
        rows = self.session.execute(
            select(
                RfmCustomerMetric.segment,
                func.count(),
                func.sum(RfmCustomerMetric.monetary),
            )
            .where(RfmCustomerMetric.rfm_snapshot_id == snapshot_id)
            .group_by(RfmCustomerMetric.segment)
            .order_by(func.count().desc(), RfmCustomerMetric.segment)
        ).all()
        return [(row[0], int(row[1]), Decimal(row[2] or 0)) for row in rows]
