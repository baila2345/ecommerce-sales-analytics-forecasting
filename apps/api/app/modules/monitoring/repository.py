from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import ForecastBatch


class MonitoringRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def succeeded_batches_for_run(self, run_id: int) -> list[ForecastBatch]:
        return list(
            self.session.scalars(
                select(ForecastBatch)
                .where(
                    ForecastBatch.point_model_run_id == run_id,
                    ForecastBatch.status == "succeeded",
                )
                .order_by(ForecastBatch.origin_date, ForecastBatch.id)
                .options(selectinload(ForecastBatch.points))
            ).all()
        )
