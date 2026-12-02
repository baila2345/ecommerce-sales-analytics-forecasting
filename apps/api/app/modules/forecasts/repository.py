from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from sqlalchemy.orm import selectinload

from app.db.models import DailySale, DatasetSnapshot, ForecastBatch


class ForecastRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def latest_ready_snapshot(self) -> DatasetSnapshot | None:
        return self.session.scalar(
            select(DatasetSnapshot)
            .where(DatasetSnapshot.status == "ready")
            .order_by(
                DatasetSnapshot.created_at.desc(), DatasetSnapshot.id.desc()
            )
            .limit(1)
        )

    def mature_actuals(
        self, snapshot_id: int, dates: set[date]
    ) -> dict[date, Decimal]:
        if not dates:
            return {}
        rows = self.session.execute(
            select(DailySale.sales_date, DailySale.sales_value).where(
                DailySale.snapshot_id == snapshot_id,
                DailySale.sales_date.in_(dates),
                DailySale.is_mature.is_(True),
            )
        ).all()
        return {row[0]: row[1] for row in rows}

    def batch_with_lineage(self, batch_id: int) -> ForecastBatch | None:
        return self.session.scalar(
            select(ForecastBatch)
            .where(ForecastBatch.id == batch_id)
            .options(
                selectinload(ForecastBatch.points),
                selectinload(ForecastBatch.point_artifact),
            )
        )
