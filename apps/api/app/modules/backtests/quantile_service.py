from datetime import timedelta
from hashlib import sha256
import json

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.base import utc_now
from app.db.models import (
    IntervalModelActivation,
    ModelArtifact,
    ModelArtifactStatus,
    ModelRun,
    ModelRunStatus,
    ModelSelectionStatus,
    User,
)
from app.modules.backtests.artifact_store import ArtifactStore
from app.modules.backtests.engine import (
    evaluate_temporal_holdout,
    run_temporal_rolling_backtest,
)
from app.modules.backtests.features.direct_revenue import DIRECT_FEATURE_SCHEMA_HASH
from app.modules.backtests.models.quantile_lightgbm import (
    QuantileLightGBMModel,
    fit_quantile_artifact,
    interval_metrics,
)
from app.modules.backtests.queue import BacktestDispatcher
from app.modules.backtests.repository import BacktestRepository
from app.modules.backtests.schemas import ModelArtifactResponse


class QuantileTrainingService:
    MODEL_CODE = "Q1"
    MODEL_VERSION = "quantile-lightgbm-v1"
    FIT_POLICY_VERSION = "quantile-final-fit-all-mature-v1"
    TIMEOUT = timedelta(minutes=65)

    def __init__(
        self,
        session: Session,
        dispatcher: BacktestDispatcher | None = None,
        artifact_store: ArtifactStore | None = None,
    ) -> None:
        self.session = session
        self.repository = BacktestRepository(session)
        self.dispatcher = dispatcher
        self.artifact_store = artifact_store or ArtifactStore(get_settings().artifact_path)

    def enqueue(self, selection_id: int, user: User) -> ModelArtifactResponse:
        if self.dispatcher is None:
            raise RuntimeError("A model dispatcher is required")
        self._expire_stale()
        selection = self.repository.get_selection(selection_id)
        if selection is None:
            raise AppError(status_code=404, code="MODEL_SELECTION_NOT_FOUND", message="Model selection was not found")
        if selection.status != ModelSelectionStatus.HOLDOUT_SUCCEEDED.value:
            raise AppError(status_code=409, code="HOLDOUT_EVALUATION_REQUIRED", message="The sealed holdout must succeed first")
        point = self.repository.latest_artifact_for_selection(
            selection_id, model_code=selection.selected_run.model_code
        )
        if point is None or point.status != ModelArtifactStatus.SUCCEEDED.value:
            raise AppError(status_code=409, code="POINT_ARTIFACT_REQUIRED", message="A successful selected point artifact is required")
        key = self._key(selection.selection_key, point.id)
        existing = self.repository.artifact_by_training_key(key)
        if existing is not None and existing.status != ModelArtifactStatus.FAILED.value:
            return self._response(existing)
        snapshot = self.repository.ready_snapshot(selection.dataset_fingerprint)
        if snapshot is None or snapshot.id != selection.snapshot_id:
            raise AppError(status_code=409, code="SELECTED_DATASET_NOT_ACTIVE", message="The selected dataset is no longer active")
        training_as_of = min(snapshot.source_max_date, snapshot.mature_until + timedelta(days=snapshot.maturity_days))
        run_config = self._run_config(selection.selected_run.config_json)
        run_key = self._run_key(selection.selection_key, point.id, run_config)
        quantile_run = self.repository.run_by_experiment_key(run_key)
        if quantile_run is None:
            quantile_run = ModelRun(
                snapshot_id=selection.snapshot_id,
                dataset_fingerprint=selection.dataset_fingerprint,
                model_code=self.MODEL_CODE,
                target=selection.target,
                horizon_days=selection.horizon_days,
                status=ModelRunStatus.QUEUED.value,
                config_json=run_config,
                experiment_key=run_key,
                holdout_from=selection.holdout_from,
                holdout_to=selection.holdout_to,
                created_by_id=user.id,
                started_at=utc_now(),
            )
            self.session.add(quantile_run)
            self.session.flush()
        else:
            quantile_run.status = ModelRunStatus.QUEUED.value
            quantile_run.error_json = None
            quantile_run.metrics_json = None
            quantile_run.started_at = utc_now()
            quantile_run.completed_at = None
        artifact = existing or ModelArtifact(
            training_key=key,
            selection_id=selection.id,
            source_run_id=quantile_run.id,
            snapshot_id=selection.snapshot_id,
            dataset_fingerprint=selection.dataset_fingerprint,
            model_code=self.MODEL_CODE,
            target=selection.target,
            horizon_days=selection.horizon_days,
            fit_policy_version=self.FIT_POLICY_VERSION,
            training_as_of=training_as_of,
            label_cutoff=snapshot.mature_until,
            created_by_id=user.id,
        )
        artifact.status = ModelArtifactStatus.QUEUED.value
        artifact.error_json = None
        artifact.started_at = utc_now()
        artifact.completed_at = None
        artifact.artifact_path = None
        artifact.artifact_sha256 = None
        artifact.metadata_json = None
        self.session.add(artifact)
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            concurrent = self.repository.artifact_by_training_key(key)
            if concurrent is None:
                raise
            return self._response(concurrent)
        try:
            artifact.job_id = self.dispatcher.enqueue_quantile(artifact.id)
            self.session.commit()
        except Exception as exc:
            artifact.status = ModelArtifactStatus.FAILED.value
            artifact.error_json = {"code": "QUANTILE_QUEUE_UNAVAILABLE", "message": str(exc), "stage": "enqueue"}
            artifact.completed_at = utc_now()
            artifact.source_run.status = ModelRunStatus.FAILED.value
            artifact.source_run.error_json = artifact.error_json
            artifact.source_run.completed_at = artifact.completed_at
            self.session.commit()
            raise AppError(status_code=503, code="QUANTILE_QUEUE_UNAVAILABLE", message="The quantile training queue is unavailable") from exc
        return self._response(artifact)

    def execute(self, artifact_id: int) -> ModelArtifactResponse:
        artifact = self.repository.get_artifact(artifact_id, for_update=True)
        if artifact is None:
            raise ValueError(f"Artifact {artifact_id} was not found")
        if artifact.status == ModelArtifactStatus.SUCCEEDED.value:
            return self._response(artifact)
        if artifact.status != ModelArtifactStatus.QUEUED.value:
            raise ValueError(f"Artifact cannot start from {artifact.status}")
        artifact.status = ModelArtifactStatus.RUNNING.value
        artifact.started_at = utc_now()
        self.session.commit()
        try:
            config = self._config(artifact.source_run.config_json)
            artifact.source_run.status = ModelRunStatus.RUNNING.value
            artifact.source_run.started_at = utc_now()
            artifact.source_run.error_json = None
            self.session.commit()
            dataset = self.repository.backtest_dataset(artifact.snapshot_id)
            model = QuantileLightGBMModel(**config)
            validation = run_temporal_rolling_backtest(
                dataset,
                model=model,
                horizon_days=artifact.horizon_days,
                holdout_days=int(artifact.source_run.config_json["holdout_days"]),
                min_train_days=int(artifact.source_run.config_json["min_train_days"]),
                step_days=int(artifact.source_run.config_json["step_days"]),
            )
            all_points = [point for fold in validation.folds for point in fold.predictions]
            holdout = evaluate_temporal_holdout(
                dataset,
                model=model,
                horizon_days=artifact.horizon_days,
                holdout_days=int(artifact.source_run.config_json["holdout_days"]),
                min_train_days=int(artifact.source_run.config_json["min_train_days"]),
            )
            fitted = fit_quantile_artifact(
                dataset, training_as_of=artifact.training_as_of,
                horizon_days=artifact.horizon_days, **config,
            )
            metadata = {
                "artifact_version": self.MODEL_VERSION,
                "model_code": self.MODEL_CODE,
                "model_version": self.MODEL_VERSION,
                "selection_id": artifact.selection_id,
                "source_run_id": artifact.source_run_id,
                "dataset_fingerprint": artifact.dataset_fingerprint,
                "feature_schema_hash": DIRECT_FEATURE_SCHEMA_HASH,
                "horizon_days": artifact.horizon_days,
                "training_as_of": artifact.training_as_of.isoformat(),
                "label_cutoff": artifact.label_cutoff.isoformat(),
                "config": config,
                "validation_interval_metrics": interval_metrics(all_points),
                "validation_fold_count": len(validation.folds),
                "holdout_interval_metrics": interval_metrics(holdout.predictions),
                "holdout_from": holdout.holdout_from.isoformat(),
                "holdout_to": holdout.holdout_to.isoformat(),
                **fitted.metadata,
            }
            stored = self.artifact_store.write_quantile(
                artifact_id=artifact.id, selection_id=artifact.selection_id,
                training_key=artifact.training_key,
                dataset_fingerprint=artifact.dataset_fingerprint,
                artifact=fitted.artifact, metadata=metadata,
            )
            self.artifact_store.load_quantile(stored.relative_path, stored.sha256)
            artifact.artifact_path = stored.relative_path
            artifact.artifact_sha256 = stored.sha256
            artifact.metadata_json = stored.metadata
            artifact.status = ModelArtifactStatus.SUCCEEDED.value
            artifact.completed_at = utc_now()
            artifact.source_run.status = ModelRunStatus.SUCCEEDED.value
            # Interval metrics live in artifact metadata because BacktestRunResponse
            # intentionally models only point MAE/RMSE/WAPE aggregates.
            artifact.source_run.metrics_json = None
            artifact.source_run.completed_at = artifact.completed_at
            self.session.commit()
        except Exception as exc:
            self.session.rollback()
            failed = self.repository.get_artifact(artifact_id)
            assert failed is not None
            failed.status = ModelArtifactStatus.FAILED.value
            failed.error_json = {"code": "QUANTILE_TRAIN_FAILED", "message": str(exc), "stage": "fit_or_persist", "error_type": type(exc).__name__}
            failed.completed_at = utc_now()
            failed.source_run.status = ModelRunStatus.FAILED.value
            failed.source_run.error_json = failed.error_json
            failed.source_run.completed_at = failed.completed_at
            self.session.commit()
            raise
        return self._response(artifact)

    def get(self, artifact_id: int) -> ModelArtifactResponse:
        self._expire_stale()
        artifact = self.repository.get_artifact(artifact_id)
        if artifact is None or artifact.model_code != self.MODEL_CODE:
            raise AppError(status_code=404, code="QUANTILE_ARTIFACT_NOT_FOUND", message="Quantile artifact was not found")
        return self._response(artifact)

    def latest(self, selection_id: int) -> ModelArtifactResponse:
        artifact = self.repository.latest_artifact_for_selection(selection_id, model_code=self.MODEL_CODE)
        if artifact is None:
            raise AppError(status_code=404, code="QUANTILE_ARTIFACT_NOT_FOUND", message="Quantile artifact was not found")
        return self._response(artifact)

    def activate(self, artifact_id: int, user: User) -> ModelArtifactResponse:
        artifact = self.repository.get_artifact(artifact_id)
        if artifact is None or artifact.model_code != self.MODEL_CODE:
            raise AppError(status_code=404, code="QUANTILE_ARTIFACT_NOT_FOUND", message="Quantile artifact was not found")
        if artifact.status != ModelArtifactStatus.SUCCEEDED.value:
            raise AppError(status_code=409, code="SUCCEEDED_ARTIFACT_REQUIRED", message="A successful quantile artifact is required")
        if (
            artifact.source_run.model_code != self.MODEL_CODE
            or artifact.source_run.config_json.get("model_version")
            != self.MODEL_VERSION
            or artifact.source_run.config_json.get("feature_schema_hash")
            != DIRECT_FEATURE_SCHEMA_HASH
        ):
            raise AppError(
                status_code=409,
                code="QUANTILE_MODEL_VERSION_OBSOLETE",
                message="The quantile model or feature schema is obsolete",
            )
        assert artifact.artifact_path and artifact.artifact_sha256
        try:
            self.artifact_store.verify(
                artifact.artifact_path, artifact.artifact_sha256
            )
        except (OSError, ValueError) as exc:
            raise AppError(
                status_code=409,
                code="ARTIFACT_INTEGRITY_FAILED",
                message="The quantile artifact failed integrity verification",
            ) from exc
        activation = self.repository.interval_activation(target=artifact.target, horizon_days=artifact.horizon_days, for_update=True)
        if activation is None:
            activation = IntervalModelActivation(target=artifact.target, horizon_days=artifact.horizon_days, artifact_id=artifact.id, activated_by_id=user.id)
            self.session.add(activation)
        else:
            activation.artifact_id = artifact.id
            activation.activated_by_id = user.id
            activation.activated_at = utc_now()
        self.session.commit()
        return self._response(artifact)

    def active(self, target: str, horizon_days: int) -> ModelArtifactResponse:
        activation = self.repository.interval_activation(target=target, horizon_days=horizon_days)
        if activation is None:
            raise AppError(status_code=404, code="ACTIVE_INTERVAL_MODEL_NOT_FOUND", message="An active interval model was not found")
        return self._response(activation.artifact)

    @staticmethod
    def _config(config: dict) -> dict:
        return {
            "n_estimators": int(config["n_estimators"]),
            "learning_rate": float(config["learning_rate"]),
            "num_leaves": int(config["num_leaves"]),
            "max_depth": int(config["max_depth"]),
            "min_child_samples": int(config["min_child_samples"]),
            "seed": int(config["seed"]),
        }

    @classmethod
    def _run_config(cls, point_config: dict) -> dict:
        return {
            "model_version": cls.MODEL_VERSION,
            "feature_schema_hash": DIRECT_FEATURE_SCHEMA_HASH,
            "holdout_days": int(point_config["holdout_days"]),
            "min_train_days": int(point_config["min_train_days"]),
            "step_days": int(point_config["step_days"]),
            "n_estimators": int(point_config["m2_n_estimators"]),
            "learning_rate": float(point_config["m2_learning_rate"]),
            "num_leaves": int(point_config["m2_num_leaves"]),
            "max_depth": int(point_config["m2_max_depth"]),
            "min_child_samples": int(point_config["m2_min_child_samples"]),
            "seed": int(point_config["m2_seed"]),
            "quantiles": [0.1, 0.5, 0.9],
        }

    @classmethod
    def _run_key(
        cls, selection_key: str, point_artifact_id: int, config: dict
    ) -> str:
        payload = json.dumps(
            {
                "selection_key": selection_key,
                "point_artifact_id": point_artifact_id,
                "config": config,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return sha256(payload.encode()).hexdigest()

    @classmethod
    def _key(cls, selection_key: str, point_artifact_id: int) -> str:
        payload = json.dumps({"selection_key": selection_key, "point_artifact_id": point_artifact_id, "model_version": cls.MODEL_VERSION, "fit_policy_version": cls.FIT_POLICY_VERSION}, sort_keys=True, separators=(",", ":"))
        return sha256(payload.encode()).hexdigest()

    def _expire_stale(self) -> None:
        for artifact in self.repository.stale_artifacts(
            utc_now() - self.TIMEOUT, model_code=self.MODEL_CODE
        ):
            artifact.status = ModelArtifactStatus.FAILED.value
            artifact.error_json = {"code": "STALE_QUANTILE_TRAIN", "message": "The worker did not finish quantile training in time", "stage": "worker"}
            artifact.completed_at = utc_now()
            artifact.source_run.status = ModelRunStatus.FAILED.value
            artifact.source_run.error_json = artifact.error_json
            artifact.source_run.completed_at = artifact.completed_at
        self.session.commit()

    def _response(self, artifact: ModelArtifact) -> ModelArtifactResponse:
        return ModelArtifactResponse(
            id=artifact.id, status=artifact.status, selection_id=artifact.selection_id,
            source_run_id=artifact.source_run_id, model_code=artifact.model_code,
            dataset_fingerprint=artifact.dataset_fingerprint, snapshot_id=artifact.snapshot_id,
            target=artifact.target, horizon_days=artifact.horizon_days,
            fit_policy_version=artifact.fit_policy_version, training_as_of=artifact.training_as_of,
            label_cutoff=artifact.label_cutoff, artifact_path=artifact.artifact_path,
            artifact_sha256=artifact.artifact_sha256, metadata=artifact.metadata_json,
            is_active=self.repository.interval_activation_for_artifact(artifact.id) is not None,
            job_id=artifact.job_id, error=artifact.error_json, created_at=artifact.created_at,
            started_at=artifact.started_at, completed_at=artifact.completed_at,
        )
