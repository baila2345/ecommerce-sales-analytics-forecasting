"""Create reproducible RFM snapshots and customer metrics.

Revision ID: 0013
Revises: 0012
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rfm_snapshots",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("snapshot_key", sa.String(length=64), nullable=False),
        sa.Column("dataset_snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("window_days", sa.Integer(), nullable=False),
        sa.Column("window_start_date", sa.Date(), nullable=False),
        sa.Column("scoring_version", sa.String(length=64), nullable=False),
        sa.Column("scoring_method", sa.String(length=64), nullable=False),
        sa.Column("segment_rules_version", sa.String(length=64), nullable=False),
        sa.Column("cutoff_metadata", sa.JSON(), nullable=False),
        sa.Column("segment_rules", sa.JSON(), nullable=False),
        sa.Column("summary_json", sa.JSON(), nullable=False),
        sa.Column("customer_count", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "customer_count >= 0",
            name=op.f("ck_rfm_snapshots_non_negative_customer_count"),
        ),
        sa.CheckConstraint(
            "window_start_date <= as_of_date",
            name=op.f("ck_rfm_snapshots_date_range"),
        ),
        sa.CheckConstraint(
            "window_days BETWEEN 30 AND 730",
            name=op.f("ck_rfm_snapshots_window_days"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_rfm_snapshots_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_snapshot_id"],
            ["dataset_snapshots.id"],
            name=op.f("fk_rfm_snapshots_dataset_snapshot_id_dataset_snapshots"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rfm_snapshots")),
        sa.UniqueConstraint(
            "snapshot_key", name=op.f("uq_rfm_snapshots_snapshot_key")
        ),
    )
    op.create_index(
        op.f("ix_rfm_snapshots_created_by_id"),
        "rfm_snapshots",
        ["created_by_id"],
    )
    op.create_index(
        op.f("ix_rfm_snapshots_dataset_fingerprint"),
        "rfm_snapshots",
        ["dataset_fingerprint"],
    )
    op.create_index(
        op.f("ix_rfm_snapshots_dataset_snapshot_id"),
        "rfm_snapshots",
        ["dataset_snapshot_id"],
    )
    op.create_index(
        "ix_rfm_snapshots_dataset_as_of",
        "rfm_snapshots",
        ["dataset_fingerprint", "as_of_date", "created_at"],
    )

    op.create_table(
        "rfm_customer_metrics",
        sa.Column("rfm_snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("customer_unique_id", sa.String(length=32), nullable=False),
        sa.Column("first_purchase_date", sa.Date(), nullable=False),
        sa.Column("last_purchase_date", sa.Date(), nullable=False),
        sa.Column("recency_days", sa.Integer(), nullable=False),
        sa.Column("frequency", sa.Integer(), nullable=False),
        sa.Column("monetary", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("r_score", sa.SmallInteger(), nullable=False),
        sa.Column("f_score", sa.SmallInteger(), nullable=False),
        sa.Column("m_score", sa.SmallInteger(), nullable=False),
        sa.Column("segment", sa.String(length=32), nullable=False),
        sa.Column("lifecycle", sa.String(length=20), nullable=False),
        sa.CheckConstraint(
            "f_score BETWEEN 1 AND 5",
            name=op.f("ck_rfm_customer_metrics_f_score"),
        ),
        sa.CheckConstraint(
            "frequency >= 1",
            name=op.f("ck_rfm_customer_metrics_positive_frequency"),
        ),
        sa.CheckConstraint(
            "lifecycle IN ('new', 'returning')",
            name=op.f("ck_rfm_customer_metrics_lifecycle"),
        ),
        sa.CheckConstraint(
            "m_score BETWEEN 1 AND 5",
            name=op.f("ck_rfm_customer_metrics_m_score"),
        ),
        sa.CheckConstraint(
            "monetary >= 0",
            name=op.f("ck_rfm_customer_metrics_non_negative_monetary"),
        ),
        sa.CheckConstraint(
            "r_score BETWEEN 1 AND 5",
            name=op.f("ck_rfm_customer_metrics_r_score"),
        ),
        sa.CheckConstraint(
            "recency_days >= 0",
            name=op.f("ck_rfm_customer_metrics_non_negative_recency"),
        ),
        sa.ForeignKeyConstraint(
            ["rfm_snapshot_id"],
            ["rfm_snapshots.id"],
            name=op.f(
                "fk_rfm_customer_metrics_rfm_snapshot_id_rfm_snapshots"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "rfm_snapshot_id",
            "customer_unique_id",
            name=op.f("pk_rfm_customer_metrics"),
        ),
    )
    op.create_index(
        "ix_rfm_customer_metrics_lifecycle",
        "rfm_customer_metrics",
        ["rfm_snapshot_id", "lifecycle"],
    )
    op.create_index(
        "ix_rfm_customer_metrics_segment",
        "rfm_customer_metrics",
        ["rfm_snapshot_id", "segment"],
    )


def downgrade() -> None:
    # These tables contain only reproducible derived analytics. Source Olist data,
    # dataset snapshots and all user-owned records are deliberately preserved.
    op.drop_table("rfm_customer_metrics")
    op.drop_table("rfm_snapshots")
