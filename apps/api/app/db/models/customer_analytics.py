from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utc_now


class RfmSnapshot(Base):
    __tablename__ = "rfm_snapshots"
    __table_args__ = (
        CheckConstraint("window_days BETWEEN 30 AND 730", name="window_days"),
        CheckConstraint("window_start_date <= as_of_date", name="date_range"),
        CheckConstraint("customer_count >= 0", name="non_negative_customer_count"),
        UniqueConstraint("snapshot_key", name="uq_rfm_snapshots_snapshot_key"),
        Index(
            "ix_rfm_snapshots_dataset_as_of",
            "dataset_fingerprint",
            "as_of_date",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    snapshot_key: Mapped[str] = mapped_column(String(64), nullable=False)
    dataset_snapshot_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("dataset_snapshots.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    dataset_fingerprint: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True
    )
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    window_days: Mapped[int] = mapped_column(Integer, nullable=False)
    window_start_date: Mapped[date] = mapped_column(Date, nullable=False)
    scoring_version: Mapped[str] = mapped_column(String(64), nullable=False)
    scoring_method: Mapped[str] = mapped_column(String(64), nullable=False)
    segment_rules_version: Mapped[str] = mapped_column(String(64), nullable=False)
    cutoff_metadata: Mapped[dict] = mapped_column(JSON, nullable=False)
    segment_rules: Mapped[dict] = mapped_column(JSON, nullable=False)
    summary_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    customer_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utc_now,
        server_default=func.current_timestamp(),
    )

    metrics: Mapped[list["RfmCustomerMetric"]] = relationship(
        back_populates="snapshot",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="RfmCustomerMetric.customer_unique_id",
    )


class RfmCustomerMetric(Base):
    __tablename__ = "rfm_customer_metrics"
    __table_args__ = (
        CheckConstraint("recency_days >= 0", name="non_negative_recency"),
        CheckConstraint("frequency >= 1", name="positive_frequency"),
        CheckConstraint("monetary >= 0", name="non_negative_monetary"),
        CheckConstraint("r_score BETWEEN 1 AND 5", name="r_score"),
        CheckConstraint("f_score BETWEEN 1 AND 5", name="f_score"),
        CheckConstraint("m_score BETWEEN 1 AND 5", name="m_score"),
        CheckConstraint("lifecycle IN ('new', 'returning')", name="lifecycle"),
        Index("ix_rfm_customer_metrics_segment", "rfm_snapshot_id", "segment"),
        Index(
            "ix_rfm_customer_metrics_lifecycle", "rfm_snapshot_id", "lifecycle"
        ),
    )

    rfm_snapshot_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("rfm_snapshots.id", ondelete="CASCADE"),
        primary_key=True,
    )
    customer_unique_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    first_purchase_date: Mapped[date] = mapped_column(Date, nullable=False)
    last_purchase_date: Mapped[date] = mapped_column(Date, nullable=False)
    recency_days: Mapped[int] = mapped_column(Integer, nullable=False)
    frequency: Mapped[int] = mapped_column(Integer, nullable=False)
    monetary: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    r_score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    f_score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    m_score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    segment: Mapped[str] = mapped_column(String(32), nullable=False)
    lifecycle: Mapped[str] = mapped_column(String(20), nullable=False)

    snapshot: Mapped[RfmSnapshot] = relationship(back_populates="metrics")
