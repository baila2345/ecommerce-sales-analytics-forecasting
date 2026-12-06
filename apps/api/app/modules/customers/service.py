from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from math import ceil

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.models import RfmCustomerMetric, RfmSnapshot, User
from app.modules.customers.repository import CustomerRepository
from app.modules.customers.schemas import (
    CustomerGrowthMetrics,
    CustomerLifecycleSummary,
    CustomerPeriodMetrics,
    RfmCustomerResponse,
    RfmPageResponse,
    RfmSegmentResponse,
    RfmSnapshotCreateRequest,
    RfmSnapshotHistoryResponse,
)


@dataclass
class _Metric:
    customer_unique_id: str
    first_purchase_date: date
    last_purchase_date: date
    recency_days: int
    frequency: int
    monetary: Decimal
    lifecycle: str
    r_score: int = 1
    f_score: int = 1
    m_score: int = 1


class CustomerService:
    SCORING_VERSION = "rfm-stable-rank-v2"
    SCORING_METHOD = "stable_rank_quintile_v2"
    SEGMENT_RULES_VERSION = "rfm-segments-v1"
    SEGMENT_RULES = {
        "champions": "R>=4 and F>=4 and M>=4",
        "loyal": "R>=3 and F>=4",
        "promising": "R>=4 and F<=2",
        "at_risk": "R<=2 and F>=3",
        "hibernating": "R<=2 and F<=2",
        "big_spenders": "M>=4",
        "regular": "fallback",
    }

    def __init__(self, session: Session) -> None:
        self.session = session
        self.repository = CustomerRepository(session)

    def create(
        self,
        request: RfmSnapshotCreateRequest,
        user: User,
        *,
        page: int = 1,
        page_size: int = 20,
    ) -> RfmPageResponse:
        dataset = self.repository.ready_dataset(request.dataset_fingerprint)
        if dataset is None:
            raise AppError(
                status_code=404,
                code="DATASET_SNAPSHOT_NOT_FOUND",
                message="A ready dataset snapshot was not found",
            )
        if request.as_of_date > dataset.mature_until:
            raise AppError(
                status_code=422,
                code="RFM_AS_OF_NOT_MATURE",
                message="RFM as_of_date must not exceed the mature dataset cutoff",
                details={"mature_until": dataset.mature_until.isoformat()},
            )
        if request.as_of_date < dataset.source_min_date:
            raise AppError(
                status_code=422,
                code="RFM_AS_OF_BEFORE_DATASET",
                message="RFM as_of_date is before the dataset starts",
            )
        key = self._snapshot_key(request)
        existing = self.repository.snapshot_by_key(key)
        if existing is not None:
            return self._page(existing, page, page_size)

        window_start = request.as_of_date - timedelta(days=request.window_days - 1)
        previous_to = window_start - timedelta(days=1)
        previous_from = previous_to - timedelta(days=request.window_days - 1)
        current_orders = self.repository.order_values(
            window_start, request.as_of_date
        )
        if not current_orders:
            raise AppError(
                status_code=422,
                code="RFM_EMPTY_WINDOW",
                message="No eligible delivered orders exist in the RFM window",
            )
        previous_orders = self.repository.order_values(previous_from, previous_to)
        customer_ids = {row[0] for row in current_orders + previous_orders}
        first_dates = self.repository.first_purchase_dates(
            customer_ids, request.as_of_date
        )
        metrics = self._build_metrics(
            current_orders,
            first_dates,
            window_start,
            request.as_of_date,
        )
        cutoff_metadata = self._score(metrics)
        current_summary = self._period_summary(
            current_orders, first_dates, window_start, request.as_of_date
        )
        previous_summary = self._period_summary(
            previous_orders, first_dates, previous_from, previous_to
        )
        summary = {
            "current": current_summary,
            "previous": previous_summary,
            "growth_percent": {
                name: self._growth(current_summary[name], previous_summary[name])
                for name in ("customers", "new_customers", "returning_customers")
            },
        }
        snapshot = RfmSnapshot(
            snapshot_key=key,
            dataset_snapshot_id=dataset.id,
            dataset_fingerprint=request.dataset_fingerprint,
            as_of_date=request.as_of_date,
            window_days=request.window_days,
            window_start_date=window_start,
            scoring_version=self.SCORING_VERSION,
            scoring_method=self.SCORING_METHOD,
            segment_rules_version=self.SEGMENT_RULES_VERSION,
            cutoff_metadata=cutoff_metadata,
            segment_rules=self.SEGMENT_RULES,
            summary_json=summary,
            customer_count=len(metrics),
            created_by_id=user.id,
        )
        self.session.add(snapshot)
        try:
            self.session.flush()
            self.session.add_all(
                [
                    RfmCustomerMetric(
                        rfm_snapshot_id=snapshot.id,
                        customer_unique_id=metric.customer_unique_id,
                        first_purchase_date=metric.first_purchase_date,
                        last_purchase_date=metric.last_purchase_date,
                        recency_days=metric.recency_days,
                        frequency=metric.frequency,
                        monetary=metric.monetary,
                        r_score=metric.r_score,
                        f_score=metric.f_score,
                        m_score=metric.m_score,
                        segment=self._segment(metric),
                        lifecycle=metric.lifecycle,
                    )
                    for metric in metrics
                ]
            )
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            concurrent = self.repository.snapshot_by_key(key)
            if concurrent is None:
                raise
            snapshot = concurrent
        return self._page(snapshot, page, page_size)

    def get(self, snapshot_id: int, page: int, page_size: int) -> RfmPageResponse:
        snapshot = self.repository.snapshot(snapshot_id)
        if snapshot is None:
            raise AppError(
                status_code=404,
                code="RFM_SNAPSHOT_NOT_FOUND",
                message="RFM snapshot was not found",
            )
        return self._page(snapshot, page, page_size)

    def history(
        self, fingerprint: str, limit: int
    ) -> list[RfmSnapshotHistoryResponse]:
        if self.repository.ready_dataset(fingerprint) is None:
            raise AppError(
                status_code=404,
                code="DATASET_SNAPSHOT_NOT_FOUND",
                message="A ready dataset snapshot was not found",
            )
        return [self._history(item) for item in self.repository.history(fingerprint, limit)]

    @staticmethod
    def _build_metrics(
        orders: list[tuple[str, str, date, Decimal]],
        first_dates: dict[str, date],
        window_start: date,
        as_of_date: date,
    ) -> list[_Metric]:
        grouped: dict[str, list[tuple[str, date, Decimal]]] = defaultdict(list)
        for customer_id, order_id, purchase_date, value in orders:
            grouped[customer_id].append((order_id, purchase_date, value))
        return [
            _Metric(
                customer_unique_id=customer_id,
                first_purchase_date=first_dates[customer_id],
                last_purchase_date=max(row[1] for row in rows),
                recency_days=(as_of_date - max(row[1] for row in rows)).days,
                frequency=len({row[0] for row in rows}),
                monetary=sum((row[2] for row in rows), Decimal("0")),
                lifecycle=(
                    "new" if first_dates[customer_id] >= window_start else "returning"
                ),
            )
            for customer_id, rows in grouped.items()
        ]

    def _score(self, metrics: list[_Metric]) -> dict:
        definitions = (
            ("recency", "recency_days", "r_score", True),
            ("frequency", "frequency", "f_score", False),
            ("monetary", "monetary", "m_score", False),
        )
        metadata: dict[str, dict] = {}
        for name, value_attr, score_attr, lower_is_better in definitions:
            ordered = sorted(
                metrics,
                key=lambda item: (
                    -float(getattr(item, value_attr))
                    if lower_is_better
                    else float(getattr(item, value_attr)),
                    item.customer_unique_id,
                ),
            )
            for index, metric in enumerate(ordered):
                score = min(5, index * 5 // len(ordered) + 1)
                setattr(metric, score_attr, score)
            values = sorted(float(getattr(item, value_attr)) for item in metrics)
            ranges: dict[str, dict] = {}
            for score in range(1, 6):
                score_values = [
                    float(getattr(item, value_attr))
                    for item in metrics
                    if getattr(item, score_attr) == score
                ]
                ranges[str(score)] = {
                    "min": min(score_values) if score_values else None,
                    "max": max(score_values) if score_values else None,
                    "count": len(score_values),
                }
            metadata[name] = {
                "direction": "lower_is_better" if lower_is_better else "higher_is_better",
                "quantile_values": [
                    values[max(0, ceil(len(values) * quantile) - 1)]
                    for quantile in (0.2, 0.4, 0.6, 0.8)
                ],
                "score_ranges": ranges,
            }
        return {
            "method": self.SCORING_METHOD,
            "tie_policy": "customer_unique_id_ascending",
            "metrics": metadata,
        }

    @staticmethod
    def _period_summary(
        orders: list[tuple[str, str, date, Decimal]],
        first_dates: dict[str, date],
        date_from: date,
        date_to: date,
    ) -> dict:
        customers = {row[0] for row in orders}
        new_customers = sum(
            date_from <= first_dates[customer_id] <= date_to
            for customer_id in customers
        )
        return {
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "customers": len(customers),
            "new_customers": new_customers,
            "returning_customers": len(customers) - new_customers,
        }

    @staticmethod
    def _growth(current: int, previous: int) -> float | None:
        if previous == 0:
            return None
        return (current - previous) / previous * 100.0

    @staticmethod
    def _segment(metric: _Metric) -> str:
        if metric.r_score >= 4 and metric.f_score >= 4 and metric.m_score >= 4:
            return "champions"
        if metric.r_score >= 3 and metric.f_score >= 4:
            return "loyal"
        if metric.r_score >= 4 and metric.f_score <= 2:
            return "promising"
        if metric.r_score <= 2 and metric.f_score >= 3:
            return "at_risk"
        if metric.r_score <= 2 and metric.f_score <= 2:
            return "hibernating"
        if metric.m_score >= 4:
            return "big_spenders"
        return "regular"

    def _page(
        self, snapshot: RfmSnapshot, page: int, page_size: int
    ) -> RfmPageResponse:
        items, total = self.repository.page_metrics(snapshot.id, page, page_size)
        summary = snapshot.summary_json
        return RfmPageResponse(
            **self._history(snapshot).model_dump(),
            scoring_method=snapshot.scoring_method,
            cutoff_metadata=snapshot.cutoff_metadata,
            segment_rules=snapshot.segment_rules,
            summary=CustomerLifecycleSummary(
                current=CustomerPeriodMetrics(**summary["current"]),
                previous=CustomerPeriodMetrics(**summary["previous"]),
                growth_percent=CustomerGrowthMetrics(**summary["growth_percent"]),
            ),
            segments=[
                RfmSegmentResponse(
                    segment=segment, customers=count, monetary=float(monetary)
                )
                for segment, count, monetary in self.repository.segment_distribution(
                    snapshot.id
                )
            ],
            items=[
                RfmCustomerResponse(
                    customer_unique_id=item.customer_unique_id,
                    first_purchase_date=item.first_purchase_date,
                    last_purchase_date=item.last_purchase_date,
                    recency_days=item.recency_days,
                    frequency=item.frequency,
                    monetary=float(item.monetary),
                    r_score=item.r_score,
                    f_score=item.f_score,
                    m_score=item.m_score,
                    segment=item.segment,
                    lifecycle=item.lifecycle,
                )
                for item in items
            ],
            total=total,
            page=page,
            page_size=page_size,
        )

    @staticmethod
    def _history(snapshot: RfmSnapshot) -> RfmSnapshotHistoryResponse:
        return RfmSnapshotHistoryResponse(
            id=snapshot.id,
            dataset_fingerprint=snapshot.dataset_fingerprint,
            as_of_date=snapshot.as_of_date,
            window_days=snapshot.window_days,
            window_start_date=snapshot.window_start_date,
            customer_count=snapshot.customer_count,
            scoring_version=snapshot.scoring_version,
            segment_rules_version=snapshot.segment_rules_version,
            created_at=snapshot.created_at,
        )

    @classmethod
    def _snapshot_key(cls, request: RfmSnapshotCreateRequest) -> str:
        payload = json.dumps(
            {
                "dataset_fingerprint": request.dataset_fingerprint,
                "as_of_date": request.as_of_date.isoformat(),
                "window_days": request.window_days,
                "scoring_version": cls.SCORING_VERSION,
                "segment_rules_version": cls.SEGMENT_RULES_VERSION,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return sha256(payload.encode()).hexdigest()
