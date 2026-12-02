"""Add source lineage for reconciled forecast actuals.

Revision ID: 0012
Revises: 0011
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "forecast_points",
        sa.Column("actual_snapshot_id", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "forecast_points",
        sa.Column("actual_reconciled_at", sa.DateTime(), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_forecast_points_actual_snapshot_id_dataset_snapshots"),
        "forecast_points",
        "dataset_snapshots",
        ["actual_snapshot_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        op.f("ix_forecast_points_actual_snapshot_id"),
        "forecast_points",
        ["actual_snapshot_id"],
    )


def downgrade() -> None:
    # actual_value is deliberately retained. Only derived reconciliation lineage
    # introduced by this revision is removed, so user forecast/actual data survives.
    op.drop_index(
        op.f("ix_forecast_points_actual_snapshot_id"),
        table_name="forecast_points",
    )
    op.drop_constraint(
        op.f("fk_forecast_points_actual_snapshot_id_dataset_snapshots"),
        "forecast_points",
        type_="foreignkey",
    )
    op.drop_column("forecast_points", "actual_reconciled_at")
    op.drop_column("forecast_points", "actual_snapshot_id")
