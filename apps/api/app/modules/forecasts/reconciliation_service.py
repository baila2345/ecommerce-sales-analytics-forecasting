from sqlalchemy.orm import Session

from app.db.base import utc_now
from app.db.models import ForecastBatch
from app.modules.forecasts.repository import ForecastRepository


class ActualReconciliationService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.repository = ForecastRepository(session)

    def reconcile(self, batches: list[ForecastBatch]) -> int:
        points = [
            point
            for batch in batches
            for point in batch.points
            if point.actual_value is None
        ]
        if not points:
            return 0
        snapshot = self.repository.latest_ready_snapshot()
        if snapshot is None:
            return 0
        actuals = self.repository.mature_actuals(
            snapshot.id, {point.forecast_date for point in points}
        )
        reconciled_at = utc_now()
        updated = 0
        for point in points:
            actual = actuals.get(point.forecast_date)
            if actual is None:
                continue
            point.actual_value = actual
            point.actual_snapshot_id = snapshot.id
            point.actual_reconciled_at = reconciled_at
            updated += 1
        if updated:
            self.session.commit()
        return updated
