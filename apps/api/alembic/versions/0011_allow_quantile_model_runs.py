"""Allow dedicated Quantile LightGBM model runs.

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

from alembic import op


revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_model_runs_model_code"), "model_runs", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_model_runs_model_code"),
        "model_runs",
        "model_code IN ('M0', 'M1', 'M2', 'M3', 'M4', 'Q1')",
    )


def downgrade() -> None:
    # Keep the widened constraint so existing Q1 lineage remains valid. Narrowing
    # it would fail or require deleting/relabeling user experiment data.
    pass
