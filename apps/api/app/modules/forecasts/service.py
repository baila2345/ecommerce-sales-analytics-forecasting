from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.base import utc_now
from app.db.models import (
    AuditEvent,
    ForecastBatch,
    ForecastBatchStatus,
    ForecastPoint,
    ModelArtifact,
    ModelArtifactStatus,
    User,
)
from app.modules.backtests.artifact_store import ArtifactStore
from app.modules.backtests.datasets import RevenueAsOfIndex
from app.modules.backtests.queue import BacktestDispatcher
from app.modules.backtests.repository import BacktestRepository
from app.modules.forecasts.identity import forecast_batch_key
from app.modules.forecasts.reconciliation_service import (
    ActualReconciliationService,
)
from app.modules.forecasts.schemas import (
    ForecastArtifactReadiness,
    ForecastBatchResponse,
    ForecastCreateRequest,
    ForecastReadinessResponse,
)


class ForecastService:
    POLICY_VERSION = "point-selected-m3-m4+quantile-q1-v2"
    TIMEOUT = timedelta(minutes=15)

    def __init__(
        self,
        session: Session,
        dispatcher: BacktestDispatcher | None = None,
        artifact_store: ArtifactStore | None = None,
    ) -> None:
        self.session = session
        self.repository = BacktestRepository(session)
        self.reconciliation = ActualReconciliationService(session)
        self.dispatcher = dispatcher
        self.artifact_store = artifact_store or ArtifactStore(get_settings().artifact_path)

    def enqueue(self, request: ForecastCreateRequest, user: User) -> ForecastBatchResponse:
        if self.dispatcher is None:
            raise RuntimeError("A forecast dispatcher is required")
        self._expire_stale()
        snapshot = self.repository.ready_snapshot(request.dataset_fingerprint)
        if snapshot is None:
            raise AppError(status_code=404, code="DATASET_SNAPSHOT_NOT_FOUND", message="A ready dataset snapshot was not found")
        point_activation = self.repository.activation(target=request.target, horizon_days=request.horizon_days)
        interval_activation = self.repository.interval_activation(target=request.target, horizon_days=request.horizon_days)
        if point_activation is None:
            raise AppError(status_code=409, code="ACTIVE_POINT_MODEL_REQUIRED", message=f"Forecast horizon {request.horizon_days} requires an active point artifact")
        if interval_activation is None:
            raise AppError(status_code=409, code="ACTIVE_INTERVAL_MODEL_REQUIRED", message=f"Forecast horizon {request.horizon_days} requires an active quantile artifact")
        point = point_activation.artifact
        interval = interval_activation.artifact
        feature_cutoff = request.origin_date - timedelta(days=snapshot.maturity_days)
        for artifact, role in ((point, "point"), (interval, "interval")):
            if artifact.status != ModelArtifactStatus.SUCCEEDED.value:
                raise AppError(status_code=409, code="ACTIVE_ARTIFACT_NOT_READY", message=f"The active {role} artifact is not ready")
            if artifact.snapshot_id != snapshot.id or artifact.dataset_fingerprint != request.dataset_fingerprint:
                raise AppError(status_code=409, code="ACTIVE_ARTIFACT_DATASET_MISMATCH", message=f"The active {role} artifact belongs to another dataset")
            if artifact.target != request.target or artifact.horizon_days != request.horizon_days:
                raise AppError(status_code=409, code="ACTIVE_ARTIFACT_CONTRACT_MISMATCH", message=f"The active {role} artifact has incompatible target or horizon")
            if artifact.training_as_of != request.origin_date:
                raise AppError(status_code=409, code="FORECAST_ORIGIN_MISMATCH", message="Forecast origin must equal the active artifacts' training boundary")
            if artifact.label_cutoff != feature_cutoff:
                raise AppError(status_code=409, code="FORECAST_CUTOFF_MISMATCH", message=f"The active {role} artifact has an incompatible label cutoff")
            if not artifact.artifact_path or not artifact.artifact_sha256:
                raise AppError(status_code=409, code="ACTIVE_ARTIFACT_INTEGRITY_FAILED", message=f"The active {role} artifact has incomplete integrity metadata")
            try:
                self.artifact_store.verify(
                    artifact.artifact_path, artifact.artifact_sha256
                )
            except (OSError, ValueError) as exc:
                raise AppError(status_code=409, code="ACTIVE_ARTIFACT_INTEGRITY_FAILED", message=f"The active {role} artifact failed checksum verification") from exc
        key = forecast_batch_key(
            dataset_fingerprint=request.dataset_fingerprint, target=request.target,
            horizon_days=request.horizon_days, origin_date=request.origin_date,
            feature_cutoff_date=feature_cutoff,
            point_model_run_id=point.source_run_id, point_artifact_id=point.id,
            interval_model_run_id=interval.source_run_id, interval_artifact_id=interval.id,
            forecast_policy_version=self.POLICY_VERSION,
        )
        batch = self._by_key(key)
        if batch is not None and batch.status != ForecastBatchStatus.FAILED.value:
            return self._response(batch)
        if batch is None:
            batch = ForecastBatch(
                batch_key=key, snapshot_id=snapshot.id,
                dataset_fingerprint=request.dataset_fingerprint, target=request.target,
                horizon_days=request.horizon_days, origin_date=request.origin_date,
                feature_cutoff_date=feature_cutoff,
                point_model_run_id=point.source_run_id, point_artifact_id=point.id,
                interval_model_run_id=interval.source_run_id, interval_artifact_id=interval.id,
                forecast_policy_version=self.POLICY_VERSION, created_by_id=user.id,
            )
            self.session.add(batch)
        batch.status = ForecastBatchStatus.QUEUED.value
        batch.job_id = None
        batch.error_json = None
        batch.started_at = utc_now()
        batch.generated_at = None
        batch.completed_at = None
        batch.points.clear()
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            existing = self._by_key(key)
            assert existing is not None
            return self._response(existing)
        try:
            batch.job_id = self.dispatcher.enqueue_forecast(batch.id)
            self.session.commit()
        except Exception as exc:
            batch.status = ForecastBatchStatus.FAILED.value
            batch.error_json = {"code": "FORECAST_QUEUE_UNAVAILABLE", "message": str(exc), "stage": "enqueue"}
            batch.completed_at = utc_now()
            self.session.commit()
            raise AppError(status_code=503, code="FORECAST_QUEUE_UNAVAILABLE", message="The forecast queue is unavailable") from exc
        return self._response(batch)

    def execute(self, batch_id: int) -> ForecastBatchResponse:
        batch = self._get(batch_id, for_update=True)
        if batch is None:
            raise ValueError(f"Forecast batch {batch_id} was not found")
        if batch.status == ForecastBatchStatus.SUCCEEDED.value:
            return self._response(batch)
        if batch.status != ForecastBatchStatus.QUEUED.value:
            raise ValueError(f"Forecast batch cannot start from {batch.status}")
        batch.status = ForecastBatchStatus.RUNNING.value
        batch.started_at = utc_now()
        self.session.commit()
        try:
            point_artifact = batch.point_artifact
            interval_artifact = batch.interval_artifact
            assert point_artifact.artifact_path and point_artifact.artifact_sha256
            assert interval_artifact.artifact_path and interval_artifact.artifact_sha256
            point_model = self.artifact_store.load_point(
                point_artifact.model_code,
                point_artifact.artifact_path,
                point_artifact.artifact_sha256,
            )
            interval_model = self.artifact_store.load_quantile(interval_artifact.artifact_path, interval_artifact.artifact_sha256)
            dataset = self.repository.backtest_dataset(batch.snapshot_id)
            index = RevenueAsOfIndex(dataset.revenue_events)
            dates = [batch.origin_date + timedelta(days=lead) for lead in range(1, batch.horizon_days + 1)]
            point = point_model.forecast(dataset, index, batch.origin_date, dates)
            interval = interval_model.forecast(dataset, index, batch.origin_date, dates)
            if len(point.predictions) != batch.horizon_days:
                raise ValueError("Point artifact returned an incomplete forecast")
            if (
                len(interval.predictions) != batch.horizon_days
                or interval.components is None
                or len(interval.components) != batch.horizon_days
            ):
                raise ValueError("Interval artifact returned an incomplete forecast")
            batch.points = [
                ForecastPoint(
                    forecast_date=forecast_date, actual_value=None,
                    point_value=Decimal(str(point.predictions[index_value])),
                    p10=Decimal(str(interval.components[index_value]["p10"])),
                    p50=Decimal(str(interval.components[index_value]["p50"])),
                    p90=Decimal(str(interval.components[index_value]["p90"])),
                )
                for index_value, forecast_date in enumerate(dates)
            ]
            batch.status = ForecastBatchStatus.SUCCEEDED.value
            batch.generated_at = utc_now()
            batch.completed_at = batch.generated_at
            self.session.commit()
        except Exception as exc:
            self.session.rollback()
            failed = self._get(batch_id)
            assert failed is not None
            failed.status = ForecastBatchStatus.FAILED.value
            failed.error_json = {"code": "FORECAST_GENERATION_FAILED", "message": str(exc), "stage": "generate", "error_type": type(exc).__name__}
            failed.completed_at = utc_now()
            self.session.commit()
            raise
        return self._response(batch)

    def get(self, batch_id: int) -> ForecastBatchResponse:
        self._expire_stale()
        batch = self._get(batch_id)
        if batch is None:
            raise AppError(status_code=404, code="FORECAST_BATCH_NOT_FOUND", message="Forecast batch was not found")
        self.reconciliation.reconcile([batch])
        return self._response(batch)

    def delete(self, batch_id: int, user: User) -> dict[str, int]:
        self._expire_stale()
        batch = self._get(batch_id, for_update=True)
        if batch is None:
            raise AppError(status_code=404, code="FORECAST_BATCH_NOT_FOUND", message="Forecast batch was not found")
        if batch.status not in (ForecastBatchStatus.SUCCEEDED.value, ForecastBatchStatus.FAILED.value):
            raise AppError(status_code=409, code="FORECAST_BATCH_IN_PROGRESS", message="Wait until the forecast job finishes before deleting it")
        self.session.add(AuditEvent(
            actor_id=user.id, action="forecast.delete", entity_type="forecast_batch",
            entity_id=str(batch.id),
            payload_json={"batch_key": batch.batch_key, "status": batch.status},
        ))
        self.session.delete(batch)
        self.session.commit()
        return {"id": batch_id}

    def readiness(
        self, *, dataset_fingerprint: str, target: str, horizon_days: int
    ) -> ForecastReadinessResponse:
        snapshot = self.repository.ready_snapshot(dataset_fingerprint)
        if snapshot is None:
            raise AppError(
                status_code=404,
                code="DATASET_SNAPSHOT_NOT_FOUND",
                message="A ready dataset snapshot was not found",
            )
        point_activation = self.repository.activation(
            target=target, horizon_days=horizon_days
        )
        interval_activation = self.repository.interval_activation(
            target=target, horizon_days=horizon_days
        )
        point = point_activation.artifact if point_activation else None
        interval = interval_activation.artifact if interval_activation else None
        candidate = (
            self.repository.latest_artifact_for_selection(
                point.selection_id, model_code="Q1"
            )
            if point is not None
            else None
        )
        blockers: list[str] = []
        if point is None:
            blockers.append("ACTIVE_POINT_MODEL_REQUIRED")
        if interval is None:
            blockers.append("ACTIVE_INTERVAL_MODEL_REQUIRED")
        origin_date = point.training_as_of if point is not None else None
        feature_cutoff = (
            origin_date - timedelta(days=snapshot.maturity_days)
            if origin_date is not None
            else None
        )
        for artifact, role in ((point, "POINT"), (interval, "INTERVAL")):
            if artifact is None:
                continue
            if artifact.status != ModelArtifactStatus.SUCCEEDED.value:
                blockers.append(f"{role}_ARTIFACT_NOT_READY")
            if (
                artifact.snapshot_id != snapshot.id
                or artifact.dataset_fingerprint != dataset_fingerprint
            ):
                blockers.append(f"{role}_ARTIFACT_DATASET_MISMATCH")
            if artifact.target != target or artifact.horizon_days != horizon_days:
                blockers.append(f"{role}_ARTIFACT_CONTRACT_MISMATCH")
            if origin_date is not None and artifact.training_as_of != origin_date:
                blockers.append(f"{role}_ARTIFACT_ORIGIN_MISMATCH")
            if feature_cutoff is not None and artifact.label_cutoff != feature_cutoff:
                blockers.append(f"{role}_ARTIFACT_CUTOFF_MISMATCH")
            if not artifact.artifact_path or not artifact.artifact_sha256:
                blockers.append(f"{role}_ARTIFACT_INTEGRITY_FAILED")
            else:
                try:
                    self.artifact_store.verify(
                        artifact.artifact_path, artifact.artifact_sha256
                    )
                except (OSError, ValueError):
                    blockers.append(f"{role}_ARTIFACT_INTEGRITY_FAILED")
        blockers = list(dict.fromkeys(blockers))
        return ForecastReadinessResponse(
            dataset_fingerprint=dataset_fingerprint,
            target="revenue",
            horizon_days=horizon_days,
            ready=not blockers,
            origin_date=origin_date,
            feature_cutoff_date=feature_cutoff,
            point_artifact=self._artifact_readiness(point, is_active=True),
            interval_artifact=self._artifact_readiness(interval, is_active=True),
            interval_candidate=self._artifact_readiness(
                candidate,
                is_active=(
                    interval is not None
                    and candidate is not None
                    and interval.id == candidate.id
                ),
            ),
            blockers=blockers,
        )

    def list(
        self,
        *,
        dataset_fingerprint: str | None,
        horizon_days: int | None,
        origin_date: date | None,
        batch_status: str | None,
        limit: int,
    ) -> list[ForecastBatchResponse]:
        self._expire_stale()
        statement = select(ForecastBatch).options(selectinload(ForecastBatch.points))
        if dataset_fingerprint is not None:
            statement = statement.where(ForecastBatch.dataset_fingerprint == dataset_fingerprint)
        if horizon_days is not None:
            statement = statement.where(ForecastBatch.horizon_days == horizon_days)
        if origin_date is not None:
            statement = statement.where(ForecastBatch.origin_date == origin_date)
        if batch_status is not None:
            statement = statement.where(ForecastBatch.status == batch_status)
        batches = self.session.scalars(statement.order_by(ForecastBatch.created_at.desc(), ForecastBatch.id.desc()).limit(limit)).all()
        self.reconciliation.reconcile(list(batches))
        return [self._response(batch) for batch in batches]

    def _get(self, batch_id: int, *, for_update: bool = False) -> ForecastBatch | None:
        statement = select(ForecastBatch).where(ForecastBatch.id == batch_id).options(
            selectinload(ForecastBatch.points), selectinload(ForecastBatch.point_artifact),
            selectinload(ForecastBatch.interval_artifact),
        )
        if for_update:
            statement = statement.with_for_update()
        return self.session.scalar(statement)

    def _by_key(self, key: str) -> ForecastBatch | None:
        return self.session.scalar(select(ForecastBatch).where(ForecastBatch.batch_key == key).options(selectinload(ForecastBatch.points)))

    def _expire_stale(self) -> None:
        cutoff = utc_now() - self.TIMEOUT
        stale = self.session.scalars(select(ForecastBatch).where(ForecastBatch.status.in_(("queued", "running")), ForecastBatch.started_at < cutoff)).all()
        for batch in stale:
            batch.status = ForecastBatchStatus.FAILED.value
            batch.error_json = {"code": "STALE_FORECAST_JOB", "message": "The worker did not finish forecast generation in time", "stage": "worker"}
            batch.completed_at = utc_now()
        self.session.commit()

    @staticmethod
    def _response(batch: ForecastBatch) -> ForecastBatchResponse:
        return ForecastBatchResponse.model_validate(batch)

    def _artifact_readiness(
        self, artifact: ModelArtifact | None, *, is_active: bool
    ) -> ForecastArtifactReadiness | None:
        if artifact is None:
            return None
        return ForecastArtifactReadiness(
            id=artifact.id,
            status=artifact.status,
            selection_id=artifact.selection_id,
            source_run_id=artifact.source_run_id,
            model_code=artifact.model_code,
            is_active=is_active,
            training_as_of=artifact.training_as_of,
            label_cutoff=artifact.label_cutoff,
            error=artifact.error_json,
        )
