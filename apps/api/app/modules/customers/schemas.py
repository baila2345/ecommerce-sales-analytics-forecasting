from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class RfmSnapshotCreateRequest(BaseModel):
    dataset_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    as_of_date: date
    window_days: int = Field(default=365, ge=30, le=730)


class CustomerPeriodMetrics(BaseModel):
    date_from: date
    date_to: date
    customers: int = Field(ge=0)
    new_customers: int = Field(ge=0)
    returning_customers: int = Field(ge=0)


class CustomerGrowthMetrics(BaseModel):
    customers: float | None
    new_customers: float | None
    returning_customers: float | None


class CustomerLifecycleSummary(BaseModel):
    current: CustomerPeriodMetrics
    previous: CustomerPeriodMetrics
    growth_percent: CustomerGrowthMetrics


class RfmCustomerResponse(BaseModel):
    customer_unique_id: str
    first_purchase_date: date
    last_purchase_date: date
    recency_days: int = Field(ge=0)
    frequency: int = Field(ge=1)
    monetary: float = Field(ge=0)
    r_score: int = Field(ge=1, le=5)
    f_score: int = Field(ge=1, le=5)
    m_score: int = Field(ge=1, le=5)
    segment: str
    lifecycle: Literal["new", "returning"]


class RfmSegmentResponse(BaseModel):
    segment: str
    customers: int = Field(ge=0)
    monetary: float = Field(ge=0)


class RfmSnapshotHistoryResponse(BaseModel):
    id: int = Field(ge=1)
    dataset_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    as_of_date: date
    window_days: int = Field(ge=30, le=730)
    window_start_date: date
    customer_count: int = Field(ge=0)
    scoring_version: str
    segment_rules_version: str
    created_at: datetime


class RfmPageResponse(RfmSnapshotHistoryResponse):
    scoring_method: str
    cutoff_metadata: dict
    segment_rules: dict
    summary: CustomerLifecycleSummary
    segments: list[RfmSegmentResponse]
    items: list[RfmCustomerResponse]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100)
