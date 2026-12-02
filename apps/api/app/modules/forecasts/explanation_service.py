from datetime import date

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.backtests.artifact_store import ArtifactStore
from app.modules.backtests.datasets import RevenueAsOfIndex
from app.modules.backtests.repository import BacktestRepository
from app.modules.forecasts.repository import ForecastRepository
from app.modules.forecasts.schemas import ForecastExplanationResponse


class ForecastExplanationService:
    def __init__(
        self,
        session: Session,
        artifact_store: ArtifactStore | None = None,
    ) -> None:
        self.backtests = BacktestRepository(session)
        self.forecasts = ForecastRepository(session)
        self.artifact_store = artifact_store or ArtifactStore(
            get_settings().artifact_path
        )

    def explain(
        self,
        batch_id: int,
        forecast_date: date,
        *,
        top_n: int,
    ) -> ForecastExplanationResponse:
        batch = self.forecasts.batch_with_lineage(batch_id)
        if batch is None:
            raise AppError(
                status_code=404,
                code="FORECAST_BATCH_NOT_FOUND",
                message="Forecast batch was not found",
            )
        if batch.status != "succeeded":
            raise AppError(
                status_code=409,
                code="FORECAST_NOT_READY",
                message="Forecast explanation requires a succeeded batch",
            )
        point = next(
            (
                candidate
                for candidate in batch.points
                if candidate.forecast_date == forecast_date
            ),
            None,
        )
        if point is None:
            raise AppError(
                status_code=404,
                code="FORECAST_POINT_NOT_FOUND",
                message="The requested date does not belong to this batch",
            )
        artifact = batch.point_artifact
        if artifact.model_code != "M3":
            return ForecastExplanationResponse(
                batch_id=batch.id,
                forecast_date=forecast_date,
                point_model_run_id=batch.point_model_run_id,
                point_artifact_id=batch.point_artifact_id,
                model_code=artifact.model_code,
                supported=False,
                message="Local decomposition is currently supported for M3 only",
            )
        if not artifact.artifact_path or not artifact.artifact_sha256:
            raise AppError(
                status_code=409,
                code="POINT_ARTIFACT_INTEGRITY_FAILED",
                message="Point artifact integrity metadata is incomplete",
            )
        try:
            model = self.artifact_store.load_m3(
                artifact.artifact_path, artifact.artifact_sha256
            )
        except (OSError, ValueError) as exc:
            raise AppError(
                status_code=409,
                code="POINT_ARTIFACT_INTEGRITY_FAILED",
                message="Point artifact failed checksum verification",
            ) from exc
        dataset = self.backtests.backtest_dataset(batch.snapshot_id)
        explanation = model.explain(
            dataset,
            RevenueAsOfIndex(dataset.revenue_events),
            batch.origin_date,
            forecast_date,
            top_n=top_n,
        )
        predicted = float(explanation["predicted_revenue"])
        persisted = float(point.point_value)
        if abs(predicted - persisted) > max(1e-4, abs(persisted) * 1e-6):
            raise AppError(
                status_code=409,
                code="EXPLANATION_LINEAGE_MISMATCH",
                message="Explanation output does not match the persisted forecast",
            )
        return ForecastExplanationResponse(
            batch_id=batch.id,
            forecast_date=forecast_date,
            point_model_run_id=batch.point_model_run_id,
            point_artifact_id=batch.point_artifact_id,
            model_code=artifact.model_code,
            supported=True,
            decomposition=explanation,
        )
