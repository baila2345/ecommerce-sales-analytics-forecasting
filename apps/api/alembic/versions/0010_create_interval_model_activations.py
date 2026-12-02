"""Create the active quantile artifact pointer.

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "interval_model_activations",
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
            name=op.f("ck_interval_model_activations_horizon_days"),
        ),
        sa.ForeignKeyConstraint(
            ["activated_by_id"], ["users.id"],
            name=op.f("fk_interval_model_activations_activated_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["model_artifacts.id"],
            name=op.f("fk_interval_model_activations_artifact_id_model_artifacts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_interval_model_activations")),
        sa.UniqueConstraint(
            "artifact_id", name=op.f("uq_interval_activations_artifact_id")
        ),
        sa.UniqueConstraint(
            "target", "horizon_days",
            name=op.f("uq_interval_activations_target_horizon"),
        ),
    )
    op.create_index(
        op.f("ix_interval_model_activations_artifact_id"),
        "interval_model_activations", ["artifact_id"]
    )


def downgrade() -> None:
    op.drop_table("interval_model_activations")
