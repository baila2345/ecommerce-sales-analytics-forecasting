from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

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
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utc_now
from app.db.models.dataset_snapshot import DatasetSnapshot
from app.db.models.model_artifact import ModelArtifact
from app.db.models.model_run import ModelRun
from app.db.models.user import User


class ForecastBatchStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ForecastBatch(Base):
    __tablename__ = "forecast_batches"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name="status",
        ),
        CheckConstraint("horizon_days IN (7, 30)", name="horizon_days"),
        CheckConstraint("target = 'revenue'", name="target"),
        CheckConstraint(
            "feature_cutoff_date <= origin_date", name="feature_cutoff"
        ),
        UniqueConstraint("batch_key", name="uq_forecast_batches_batch_key"),
        Index(
            "ix_forecast_batches_lookup",
            "dataset_fingerprint",
            "target",
            "horizon_days",
            "origin_date",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    batch_key: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("dataset_snapshots.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    dataset_fingerprint: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True
    )
    target: Mapped[str] = mapped_column(String(30), nullable=False)
    horizon_days: Mapped[int] = mapped_column(Integer, nullable=False)
    origin_date: Mapped[date] = mapped_column(Date, nullable=False)
    feature_cutoff_date: Mapped[date] = mapped_column(Date, nullable=False)
    point_model_run_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("model_runs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    point_artifact_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("model_artifacts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    interval_model_run_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("model_runs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    interval_artifact_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("model_artifacts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    forecast_policy_version: Mapped[str] = mapped_column(
        String(64), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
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
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    snapshot: Mapped[DatasetSnapshot] = relationship()
    point_model_run: Mapped[ModelRun] = relationship(
        foreign_keys=[point_model_run_id]
    )
    point_artifact: Mapped[ModelArtifact] = relationship(
        foreign_keys=[point_artifact_id]
    )
    interval_model_run: Mapped[ModelRun] = relationship(
        foreign_keys=[interval_model_run_id]
    )
    interval_artifact: Mapped[ModelArtifact] = relationship(
        foreign_keys=[interval_artifact_id]
    )
    created_by: Mapped[User | None] = relationship()
    points: Mapped[list["ForecastPoint"]] = relationship(
        back_populates="batch",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ForecastPoint.forecast_date",
    )


class ForecastPoint(Base):
    __tablename__ = "forecast_points"
    __table_args__ = (
        UniqueConstraint(
            "batch_id", "forecast_date", name="uq_forecast_points_batch_date"
        ),
        CheckConstraint(
            "actual_value IS NULL OR actual_value >= 0",
            name="non_negative_actual",
        ),
        CheckConstraint("point_value >= 0", name="non_negative_point"),
        CheckConstraint("p10 >= 0", name="non_negative_p10"),
        CheckConstraint("p10 <= p50", name="ordered_p10_p50"),
        CheckConstraint("p50 <= p90", name="ordered_p50_p90"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    batch_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("forecast_batches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    forecast_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    actual_value: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 6), nullable=True
    )
    actual_snapshot_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("dataset_snapshots.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    actual_reconciled_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    point_value: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    p10: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    p50: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    p90: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utc_now,
        server_default=func.current_timestamp(),
    )

    batch: Mapped[ForecastBatch] = relationship(back_populates="points")
    actual_snapshot: Mapped[DatasetSnapshot | None] = relationship()
