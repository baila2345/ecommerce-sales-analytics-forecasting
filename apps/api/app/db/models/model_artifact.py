from datetime import date, datetime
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
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utc_now
from app.db.models.model_run import ModelRun, ModelSelection
from app.db.models.user import User


class ModelArtifactStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ModelArtifact(Base):
    __tablename__ = "model_artifacts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name="status",
        ),
        CheckConstraint("horizon_days IN (7, 30)", name="horizon_days"),
        UniqueConstraint("training_key", name="uq_model_artifacts_training_key"),
        Index(
            "ix_model_artifacts_fingerprint_created",
            "dataset_fingerprint",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    training_key: Mapped[str] = mapped_column(String(64), nullable=False)
    selection_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("model_selections.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_run_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("model_runs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    snapshot_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("dataset_snapshots.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    dataset_fingerprint: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True
    )
    model_code: Mapped[str] = mapped_column(String(10), nullable=False)
    target: Mapped[str] = mapped_column(String(30), nullable=False)
    horizon_days: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    fit_policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    training_as_of: Mapped[date] = mapped_column(Date, nullable=False)
    label_cutoff: Mapped[date] = mapped_column(Date, nullable=False)
    artifact_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    artifact_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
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
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    selection: Mapped[ModelSelection] = relationship()
    source_run: Mapped[ModelRun] = relationship()


class ModelActivation(Base):
    __tablename__ = "model_activations"
    __table_args__ = (
        CheckConstraint("horizon_days IN (7, 30)", name="horizon_days"),
        UniqueConstraint(
            "target", "horizon_days", name="uq_model_activations_target_horizon"
        ),
        UniqueConstraint("artifact_id", name="uq_model_activations_artifact_id"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    target: Mapped[str] = mapped_column(String(30), nullable=False)
    horizon_days: Mapped[int] = mapped_column(Integer, nullable=False)
    artifact_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("model_artifacts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    activated_by_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    activated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utc_now,
        server_default=func.current_timestamp(),
    )

    artifact: Mapped[ModelArtifact] = relationship()
    activated_by: Mapped[User | None] = relationship()


class IntervalModelActivation(Base):
    __tablename__ = "interval_model_activations"
    __table_args__ = (
        CheckConstraint("horizon_days IN (7, 30)", name="horizon_days"),
        UniqueConstraint(
            "target", "horizon_days", name="uq_interval_activations_target_horizon"
        ),
        UniqueConstraint("artifact_id", name="uq_interval_activations_artifact_id"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True
    )
    target: Mapped[str] = mapped_column(String(30), nullable=False)
    horizon_days: Mapped[int] = mapped_column(Integer, nullable=False)
    artifact_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("model_artifacts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    activated_by_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    activated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, server_default=func.current_timestamp()
    )

    artifact: Mapped[ModelArtifact] = relationship()
    activated_by: Mapped[User | None] = relationship()
