"""Persist model selection decisions and one-time holdout evaluation.

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_selections",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("selection_key", sa.String(length=64), nullable=False),
        sa.Column("snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=30), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        sa.Column("selected_run_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_run_ids_json", sa.JSON(), nullable=False),
        sa.Column("ranking_json", sa.JSON(), nullable=False),
        sa.Column("excluded_json", sa.JSON(), nullable=False),
        sa.Column("reason_json", sa.JSON(), nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("holdout_from", sa.Date(), nullable=False),
        sa.Column("holdout_to", sa.Date(), nullable=False),
        sa.Column("holdout_metrics_json", sa.JSON(), nullable=True),
        sa.Column("holdout_predictions_json", sa.JSON(), nullable=True),
        sa.Column("job_id", sa.String(length=64), nullable=True),
        sa.Column("error_json", sa.JSON(), nullable=True),
        sa.Column("created_by_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("holdout_started_at", sa.DateTime(), nullable=True),
        sa.Column("holdout_completed_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "horizon_days IN (7, 30)",
            name=op.f("ck_model_selections_horizon_days"),
        ),
        sa.CheckConstraint(
            "status IN ('selected', 'holdout_queued', 'holdout_running', "
            "'holdout_succeeded', 'holdout_failed')",
            name=op.f("ck_model_selections_status"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_model_selections_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["selected_run_id"],
            ["model_runs.id"],
            name=op.f("fk_model_selections_selected_run_id_model_runs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["dataset_snapshots.id"],
            name=op.f("fk_model_selections_snapshot_id_dataset_snapshots"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_selections")),
        sa.UniqueConstraint(
            "selection_key", name=op.f("uq_model_selections_selection_key")
        ),
    )
    op.create_index(
        op.f("ix_model_selections_created_by_id"),
        "model_selections",
        ["created_by_id"],
    )
    op.create_index(
        op.f("ix_model_selections_dataset_fingerprint"),
        "model_selections",
        ["dataset_fingerprint"],
    )
    op.create_index(
        op.f("ix_model_selections_selected_run_id"),
        "model_selections",
        ["selected_run_id"],
    )
    op.create_index(
        op.f("ix_model_selections_snapshot_id"),
        "model_selections",
        ["snapshot_id"],
    )
    op.create_index(
        op.f("ix_model_selections_status"),
        "model_selections",
        ["status"],
    )
    op.create_index(
        "ix_model_selections_fingerprint_created",
        "model_selections",
        ["dataset_fingerprint", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_model_selections_fingerprint_created",
        table_name="model_selections",
    )
    op.drop_index(
        op.f("ix_model_selections_status"), table_name="model_selections"
    )
    op.drop_index(
        op.f("ix_model_selections_snapshot_id"),
        table_name="model_selections",
    )
    op.drop_index(
        op.f("ix_model_selections_selected_run_id"),
        table_name="model_selections",
    )
    op.drop_index(
        op.f("ix_model_selections_dataset_fingerprint"),
        table_name="model_selections",
    )
    op.drop_index(
        op.f("ix_model_selections_created_by_id"),
        table_name="model_selections",
    )
    op.drop_table("model_selections")
