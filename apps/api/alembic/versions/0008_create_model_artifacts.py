"""Create final model artifacts and active model pointers.

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_artifacts",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("training_key", sa.String(length=64), nullable=False),
        sa.Column("selection_id", sa.BigInteger(), nullable=False),
        sa.Column("source_run_id", sa.BigInteger(), nullable=False),
        sa.Column("snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("model_code", sa.String(length=10), nullable=False),
        sa.Column("target", sa.String(length=30), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("fit_policy_version", sa.String(length=64), nullable=False),
        sa.Column("training_as_of", sa.Date(), nullable=False),
        sa.Column("label_cutoff", sa.Date(), nullable=False),
        sa.Column("artifact_path", sa.String(length=512), nullable=True),
        sa.Column("artifact_sha256", sa.String(length=64), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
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
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "horizon_days IN (7, 30)",
            name=op.f("ck_model_artifacts_horizon_days"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name=op.f("ck_model_artifacts_status"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_model_artifacts_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["selection_id"],
            ["model_selections.id"],
            name=op.f("fk_model_artifacts_selection_id_model_selections"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["dataset_snapshots.id"],
            name=op.f("fk_model_artifacts_snapshot_id_dataset_snapshots"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_run_id"],
            ["model_runs.id"],
            name=op.f("fk_model_artifacts_source_run_id_model_runs"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_artifacts")),
        sa.UniqueConstraint(
            "training_key", name=op.f("uq_model_artifacts_training_key")
        ),
    )
    for column in (
        "created_by_id",
        "dataset_fingerprint",
        "selection_id",
        "snapshot_id",
        "source_run_id",
        "status",
    ):
        op.create_index(
            op.f(f"ix_model_artifacts_{column}"),
            "model_artifacts",
            [column],
        )
    op.create_index(
        "ix_model_artifacts_fingerprint_created",
        "model_artifacts",
        ["dataset_fingerprint", "created_at"],
    )

    op.create_table(
        "model_activations",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("target", sa.String(length=30), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        sa.Column("artifact_id", sa.BigInteger(), nullable=False),
        sa.Column("activated_by_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "activated_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "horizon_days IN (7, 30)",
            name=op.f("ck_model_activations_horizon_days"),
        ),
        sa.ForeignKeyConstraint(
            ["activated_by_id"],
            ["users.id"],
            name=op.f("fk_model_activations_activated_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["model_artifacts.id"],
            name=op.f("fk_model_activations_artifact_id_model_artifacts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_activations")),
        sa.UniqueConstraint(
            "artifact_id", name=op.f("uq_model_activations_artifact_id")
        ),
        sa.UniqueConstraint(
            "target",
            "horizon_days",
            name=op.f("uq_model_activations_target_horizon"),
        ),
    )
    op.create_index(
        op.f("ix_model_activations_artifact_id"),
        "model_activations",
        ["artifact_id"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_model_activations_artifact_id"),
        table_name="model_activations",
    )
    op.drop_table("model_activations")
    op.drop_index(
        "ix_model_artifacts_fingerprint_created",
        table_name="model_artifacts",
    )
    for column in reversed(
        (
            "created_by_id",
            "dataset_fingerprint",
            "selection_id",
            "snapshot_id",
            "source_run_id",
            "status",
        )
    ):
        op.drop_index(
            op.f(f"ix_model_artifacts_{column}"),
            table_name="model_artifacts",
        )
    op.drop_table("model_artifacts")
