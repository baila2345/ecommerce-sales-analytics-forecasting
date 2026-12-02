from datetime import timedelta
from statistics import fmean

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.backtests.metrics import calculate_metrics
from app.modules.forecasts.reconciliation_service import (
    ActualReconciliationService,
)
from app.modules.monitoring.repository import MonitoringRepository
from app.modules.monitoring.schemas import (
    MonitoringAlertResponse,
    MonitoringResponse,
)


class MonitoringService:
    MIN_METRIC_POINTS = 3
    MIN_INTERVAL_POINTS = 5
    WAPE_WARNING_THRESHOLD = 35.0
    INTERVAL_COVERAGE_WARNING_THRESHOLD = 0.65

    def __init__(self, session: Session) -> None:
        self.repository = MonitoringRepository(session)
        self.reconciliation = ActualReconciliationService(session)

    def get(self, run_id: int, *, window_days: int) -> MonitoringResponse:
        batches = self.repository.succeeded_batches_for_run(run_id)
        if not batches:
            raise AppError(
                status_code=404,
                code="MONITORING_RUN_NOT_FOUND",
                message="No succeeded forecast batches exist for this model run",
            )
        self.reconciliation.reconcile(batches)
        all_points = [point for batch in batches for point in batch.points]
        reconciled = [point for point in all_points if point.actual_value is not None]
        latest_date = max(
            (point.forecast_date for point in reconciled), default=None
        )
        if latest_date is None:
            window_points = all_points
            observed_from = None
        else:
            observed_from = latest_date - timedelta(days=window_days - 1)
            window_points = [
                point
                for point in all_points
                if observed_from <= point.forecast_date <= latest_date
            ]
        actual_points = [
            point for point in window_points if point.actual_value is not None
        ]
        prediction_count = len(window_points)
        actual_count = len(actual_points)
        actual_coverage = (
            actual_count / prediction_count if prediction_count else 0.0
        )
        alerts: list[MonitoringAlertResponse] = []
        metrics = None
        mean_bias = None
        interval_coverage = None
        mean_width = None
        if actual_count >= self.MIN_METRIC_POINTS:
            actual = [float(point.actual_value) for point in actual_points]
            predicted = [float(point.point_value) for point in actual_points]
            metrics = calculate_metrics(actual, predicted)
            mean_bias = fmean(
                prediction - observed
                for prediction, observed in zip(predicted, actual, strict=True)
            )
            if (
                metrics.wape is not None
                and metrics.wape > self.WAPE_WARNING_THRESHOLD
            ):
                alerts.append(
                    MonitoringAlertResponse(
                        code="HIGH_WAPE",
                        severity="warning",
                        message="WAPE vượt ngưỡng cảnh báo đã cấu hình.",
                        value=metrics.wape,
                        threshold=self.WAPE_WARNING_THRESHOLD,
                    )
                )
        else:
            alerts.append(
                MonitoringAlertResponse(
                    code="INSUFFICIENT_ACTUALS",
                    severity="info",
                    message="Chưa đủ actual trưởng thành để tính metric ổn định.",
                    value=float(actual_count),
                    threshold=float(self.MIN_METRIC_POINTS),
                )
            )
        if actual_count >= self.MIN_INTERVAL_POINTS:
            interval_coverage = sum(
                float(point.p10) <= float(point.actual_value) <= float(point.p90)
                for point in actual_points
            ) / actual_count
            mean_width = fmean(
                float(point.p90) - float(point.p10) for point in actual_points
            )
            if interval_coverage < self.INTERVAL_COVERAGE_WARNING_THRESHOLD:
                alerts.append(
                    MonitoringAlertResponse(
                        code="LOW_INTERVAL_COVERAGE",
                        severity="warning",
                        message="Coverage P10–P90 thấp hơn ngưỡng cảnh báo.",
                        value=interval_coverage,
                        threshold=self.INTERVAL_COVERAGE_WARNING_THRESHOLD,
                    )
                )
        status = (
            "pending"
            if actual_count < self.MIN_METRIC_POINTS
            else "warning"
            if any(alert.severity == "warning" for alert in alerts)
            else "healthy"
        )
        first = batches[0]
        return MonitoringResponse(
            point_model_run_id=run_id,
            dataset_fingerprint=first.dataset_fingerprint,
            horizon_days=first.horizon_days,
            window_days=window_days,
            observed_from=observed_from,
            observed_to=latest_date,
            prediction_count=prediction_count,
            actual_count=actual_count,
            actual_coverage=actual_coverage,
            mae=metrics.mae if metrics else None,
            rmse=metrics.rmse if metrics else None,
            wape=metrics.wape if metrics else None,
            mean_bias=mean_bias,
            interval_coverage_p10_p90=interval_coverage,
            mean_interval_width=mean_width,
            status=status,
            alerts=alerts,
        )
