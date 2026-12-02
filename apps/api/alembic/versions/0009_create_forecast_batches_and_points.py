"""Create forecast batch lineage and forecast points.

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "forecast_batches",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("batch_key", sa.String(length=64), nullable=False),
        sa.Column("snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=30), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        sa.Column("origin_date", sa.Date(), nullable=False),
        sa.Column("feature_cutoff_date", sa.Date(), nullable=False),
        sa.Column("point_model_run_id", sa.BigInteger(), nullable=False),
        sa.Column("point_artifact_id", sa.BigInteger(), nullable=False),
        sa.Column("interval_model_run_id", sa.BigInteger(), nullable=False),
        sa.Column("interval_artifact_id", sa.BigInteger(), nullable=False),
        sa.Column("forecast_policy_version", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=True),
        sa.Column("error_json", sa.JSON(), nullable=True),
        sa.Column("created_by_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("generated_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "feature_cutoff_date <= origin_date",
            name=op.f("ck_forecast_batches_feature_cutoff"),
        ),
        sa.CheckConstraint(
            "horizon_days IN (7, 30)",
            name=op.f("ck_forecast_batches_horizon_days"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name=op.f("ck_forecast_batches_status"),
        ),
        sa.CheckConstraint(
            "target = 'revenue'",
            name=op.f("ck_forecast_batches_target"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_forecast_batches_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["interval_artifact_id"],
            ["model_artifacts.id"],
            name=op.f(
                "fk_forecast_batches_interval_artifact_id_model_artifacts"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["interval_model_run_id"],
            ["model_runs.id"],
            name=op.f("fk_forecast_batches_interval_model_run_id_model_runs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["point_artifact_id"],
            ["model_artifacts.id"],
            name=op.f("fk_forecast_batches_point_artifact_id_model_artifacts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["point_model_run_id"],
            ["model_runs.id"],
            name=op.f("fk_forecast_batches_point_model_run_id_model_runs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["dataset_snapshots.id"],
            name=op.f("fk_forecast_batches_snapshot_id_dataset_snapshots"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forecast_batches")),
        sa.UniqueConstraint(
            "batch_key", name=op.f("uq_forecast_batches_batch_key")
        ),
    )
    for column in (
        "created_by_id",
        "dataset_fingerprint",
        "interval_artifact_id",
        "interval_model_run_id",
        "point_artifact_id",
        "point_model_run_id",
        "snapshot_id",
        "status",
    ):
        op.create_index(
            op.f(f"ix_forecast_batches_{column}"),
            "forecast_batches",
            [column],
        )
    op.create_index(
        "ix_forecast_batches_lookup",
        "forecast_batches",
        [
            "dataset_fingerprint",
            "target",
            "horizon_days",
            "origin_date",
            "created_at",
        ],
    )

    op.create_table(
        "forecast_points",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("forecast_date", sa.Date(), nullable=False),
        sa.Column("actual_value", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("point_value", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("p10", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("p50", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("p90", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "actual_value IS NULL OR actual_value >= 0",
            name=op.f("ck_forecast_points_non_negative_actual"),
        ),
        sa.CheckConstraint(
            "p10 >= 0", name=op.f("ck_forecast_points_non_negative_p10")
        ),
        sa.CheckConstraint(
            "point_value >= 0",
            name=op.f("ck_forecast_points_non_negative_point"),
        ),
        sa.CheckConstraint(
            "p10 <= p50", name=op.f("ck_forecast_points_ordered_p10_p50")
        ),
        sa.CheckConstraint(
            "p50 <= p90", name=op.f("ck_forecast_points_ordered_p50_p90")
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["forecast_batches.id"],
            name=op.f("fk_forecast_points_batch_id_forecast_batches"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forecast_points")),
        sa.UniqueConstraint(
            "batch_id",
            "forecast_date",
            name=op.f("uq_forecast_points_batch_date"),
        ),
    )
    op.create_index(
        op.f("ix_forecast_points_batch_id"),
        "forecast_points",
        ["batch_id"],
    )
    op.create_index(
        op.f("ix_forecast_points_forecast_date"),
        "forecast_points",
        ["forecast_date"],
    )


def downgrade() -> None:
    op.drop_table("forecast_points")
    op.drop_table("forecast_batches")
