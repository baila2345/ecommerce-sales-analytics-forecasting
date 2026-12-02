from datetime import timedelta
from hashlib import sha256
from importlib.metadata import version
import json
import platform

from fastapi import status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.base import utc_now
from app.db.models import (
    AuditEvent,
    ModelActivation,
    ModelArtifact,
    ModelArtifactStatus,
    ModelSelection,
    ModelSelectionStatus,
    User,
)
from app.modules.backtests.artifact_store import ArtifactStore
from app.modules.backtests.features.direct_decomposition import (
    DECOMPOSITION_FEATURE_SCHEMA_HASH,
)
from app.modules.backtests.models.ensemble import ENSEMBLE_FEATURE_SCHEMA_HASH
from app.modules.backtests.models.orders_aov_artifact import (
    fit_orders_aov_artifact,
)
from app.modules.backtests.models.weighted_ensemble_artifact import (
    fit_weighted_ensemble_artifact,
)
from app.modules.backtests.queue import BacktestDispatcher
from app.modules.backtests.repository import BacktestRepository
from app.modules.backtests.schemas import ModelArtifactResponse
from app.modules.backtests.service import BacktestService


class ModelTrainingService:
    FIT_POLICY_VERSION = "final-fit-all-mature-v2-boundary-safe"
    TRAIN_TIMEOUT = timedelta(minutes=65)
    SUPPORTED_MODEL_CODES = ("M3", "M4")

    def __init__(
        self,
        session: Session,
        dispatcher: BacktestDispatcher | None = None,
        artifact_store: ArtifactStore | None = None,
    ) -> None:
        self.session = session
        self.repository = BacktestRepository(session)
        self.dispatcher = dispatcher
        self.artifact_store = artifact_store or ArtifactStore(
            get_settings().artifact_path
        )

    def enqueue(self, selection_id: int, user: User) -> ModelArtifactResponse:
        if self.dispatcher is None:
            raise RuntimeError("A model dispatcher is required to enqueue training")
        self._expire_stale_artifacts()
        selection = self.repository.get_selection(selection_id)
        if selection is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="MODEL_SELECTION_NOT_FOUND",
                message="Model selection was not found",
            )
        self._validate_selection(selection)
        snapshot = self.repository.ready_snapshot(selection.dataset_fingerprint)
        if snapshot is None or snapshot.id != selection.snapshot_id:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="SELECTED_DATASET_NOT_ACTIVE",
                message="The selected dataset snapshot is no longer active",
            )
        training_key = self._training_key(selection)
        training_as_of = min(
            snapshot.source_max_date,
            snapshot.mature_until + timedelta(days=snapshot.maturity_days),
        )
        artifact = self.repository.artifact_by_training_key(training_key)
        if artifact is not None:
            if artifact.status != ModelArtifactStatus.FAILED.value:
                return self._response(artifact)
            artifact.status = ModelArtifactStatus.QUEUED.value
            artifact.job_id = None
            artifact.error_json = None
            artifact.started_at = utc_now()
            artifact.completed_at = None
            artifact.artifact_path = None
            artifact.artifact_sha256 = None
            artifact.metadata_json = None
            artifact.training_as_of = training_as_of
            artifact.label_cutoff = snapshot.mature_until
        else:
            run = selection.selected_run
            artifact = ModelArtifact(
                training_key=training_key,
                selection_id=selection.id,
                source_run_id=run.id,
                snapshot_id=selection.snapshot_id,
                dataset_fingerprint=selection.dataset_fingerprint,
                model_code=run.model_code,
                target=selection.target,
                horizon_days=selection.horizon_days,
                status=ModelArtifactStatus.QUEUED.value,
                fit_policy_version=self.FIT_POLICY_VERSION,
                training_as_of=training_as_of,
                label_cutoff=snapshot.mature_until,
                created_by_id=user.id,
                started_at=utc_now(),
            )
            self.session.add(artifact)
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            existing = self.repository.artifact_by_training_key(training_key)
            if existing is None:
                raise
            return self._response(existing)

        try:
            artifact.job_id = self.dispatcher.enqueue_train(artifact.id)
            self.session.commit()
        except Exception as exc:
            self.session.rollback()
            failed = self.repository.get_artifact(artifact.id)
            assert failed is not None
            failed.status = ModelArtifactStatus.FAILED.value
            failed.error_json = {
                "code": "TRAIN_QUEUE_UNAVAILABLE",
                "message": str(exc),
                "stage": "enqueue",
            }
            failed.completed_at = utc_now()
            self.session.commit()
            raise AppError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="TRAIN_QUEUE_UNAVAILABLE",
                message="The model training queue is unavailable",
            ) from exc
        persisted = self.repository.get_artifact(artifact.id)
        assert persisted is not None
        return self._response(persisted)

    def get(self, artifact_id: int) -> ModelArtifactResponse:
        self._expire_stale_artifacts()
        artifact = self.repository.get_artifact(artifact_id)
        if artifact is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="MODEL_ARTIFACT_NOT_FOUND",
                message="Model artifact was not found",
            )
        return self._response(artifact)

    def latest_for_selection(self, selection_id: int) -> ModelArtifactResponse:
        self._expire_stale_artifacts()
        selection = self.repository.get_selection(selection_id)
        if selection is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="MODEL_SELECTION_NOT_FOUND",
                message="Model selection was not found",
            )
        artifact = self.repository.latest_artifact_for_selection(
            selection_id, model_code=selection.selected_run.model_code
        )
        if artifact is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="MODEL_ARTIFACT_NOT_FOUND",
                message="A model artifact was not found for this selection",
            )
        return self._response(artifact)

    def execute(self, artifact_id: int) -> ModelArtifactResponse:
        artifact = self.repository.get_artifact(artifact_id, for_update=True)
        if artifact is None:
            raise ValueError(f"Model artifact {artifact_id} was not found")
        if artifact.status == ModelArtifactStatus.SUCCEEDED.value:
            return self._response(artifact)
        if artifact.status != ModelArtifactStatus.QUEUED.value:
            raise ValueError(
                f"Model artifact {artifact_id} cannot start from {artifact.status}"
            )
        artifact.status = ModelArtifactStatus.RUNNING.value
        artifact.started_at = utc_now()
        artifact.error_json = None
        self.session.commit()

        try:
            selection = artifact.selection
            self._validate_selection(selection)
            run = artifact.source_run
            config = run.config_json
            dataset = self.repository.backtest_dataset(artifact.snapshot_id)
            m3_config = self._model_config(config, "m3")
            if run.model_code == "M3":
                result = fit_orders_aov_artifact(
                    dataset,
                    training_as_of=artifact.training_as_of,
                    horizon_days=artifact.horizon_days,
                    **m3_config,
                )
                artifact_version = "m3-final-v1"
                feature_schema_hash = DECOMPOSITION_FEATURE_SCHEMA_HASH
                artifact_config = m3_config
            else:
                selected_alpha = config.get("selected_alpha")
                if selected_alpha is None:
                    raise ValueError("M4 selected alpha is missing")
                m2_config = self._model_config(config, "m2")
                result = fit_weighted_ensemble_artifact(
                    dataset,
                    training_as_of=artifact.training_as_of,
                    horizon_days=artifact.horizon_days,
                    alpha=float(selected_alpha),
                    m2_config=m2_config,
                    m3_config=m3_config,
                )
                artifact_version = "m4-final-v1"
                feature_schema_hash = ENSEMBLE_FEATURE_SCHEMA_HASH
                artifact_config = {
                    "alpha": float(selected_alpha),
                    "m2": m2_config,
                    "m3": m3_config,
                }
            metadata = {
                "artifact_version": artifact_version,
                "selection_id": selection.id,
                "selection_key": selection.selection_key,
                "source_run_id": run.id,
                "dataset_fingerprint": artifact.dataset_fingerprint,
                "snapshot_id": artifact.snapshot_id,
                "model_code": artifact.model_code,
                "model_version": config["model_version"],
                "feature_schema_hash": feature_schema_hash,
                "fit_policy_version": artifact.fit_policy_version,
                "training_as_of": artifact.training_as_of.isoformat(),
                "label_cutoff": artifact.label_cutoff.isoformat(),
                "horizon_days": artifact.horizon_days,
                "config": artifact_config,
                "library_versions": {
                    "python": platform.python_version(),
                    "lightgbm": version("lightgbm"),
                    "numpy": version("numpy"),
                    "pandas": version("pandas"),
                },
                "holdout_metrics": selection.holdout_metrics_json,
                "holdout_metrics_scope": "selected recipe before final refit",
                **result.metadata,
            }
            write_artifact = (
                self.artifact_store.write_m3
                if run.model_code == "M3"
                else self.artifact_store.write_m4
            )
            stored = write_artifact(
                artifact_id=artifact.id,
                selection_id=selection.id,
                training_key=artifact.training_key,
                dataset_fingerprint=artifact.dataset_fingerprint,
                artifact=result.artifact,
                metadata=metadata,
            )
            if run.model_code == "M3":
                self.artifact_store.load_m3(stored.relative_path, stored.sha256)
            else:
                self.artifact_store.load_m4(stored.relative_path, stored.sha256)
            artifact.artifact_path = stored.relative_path
            artifact.artifact_sha256 = stored.sha256
            artifact.metadata_json = stored.metadata
            artifact.status = ModelArtifactStatus.SUCCEEDED.value
            artifact.completed_at = utc_now()
            self.session.add(
                AuditEvent(
                    actor_id=artifact.created_by_id,
                    action="model.final_train_completed",
                    entity_type="model_artifact",
                    entity_id=str(artifact.id),
                    payload_json={
                        "selection_id": selection.id,
                        "source_run_id": run.id,
                        "artifact_sha256": stored.sha256,
                    },
                )
            )
            self.session.commit()
        except Exception as exc:
            self.session.rollback()
            failed = self.repository.get_artifact(artifact_id)
            assert failed is not None
            failed.status = ModelArtifactStatus.FAILED.value
            failed.error_json = {
                "code": "FINAL_TRAIN_FAILED",
                "message": str(exc),
                "stage": "fit_or_persist",
                "error_type": type(exc).__name__,
            }
            failed.completed_at = utc_now()
            self.session.commit()
            raise
        persisted = self.repository.get_artifact(artifact_id)
        assert persisted is not None
        return self._response(persisted)

    def activate_run(self, run_id: int, user: User) -> ModelArtifactResponse:
        run = self.repository.get_run(run_id)
        if run is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="MODEL_RUN_NOT_FOUND",
                message="Model run was not found",
            )
        artifact = self.repository.latest_succeeded_artifact_for_run(
            run_id
        )
        if artifact is None:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="SUCCEEDED_ARTIFACT_REQUIRED",
                message="A successful final artifact is required before activation",
            )
        self._validate_selection(artifact.selection)
        assert artifact.artifact_path is not None
        assert artifact.artifact_sha256 is not None
        try:
            self.artifact_store.verify(
                artifact.artifact_path,
                artifact.artifact_sha256,
            )
        except (OSError, ValueError) as exc:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="ARTIFACT_INTEGRITY_FAILED",
                message="The artifact files failed integrity verification",
            ) from exc

        activation = self.repository.activation(
            target=artifact.target,
            horizon_days=artifact.horizon_days,
            for_update=True,
        )
        if activation is not None and activation.artifact_id == artifact.id:
            return self._response(artifact)
        if activation is None:
            activation = ModelActivation(
                target=artifact.target,
                horizon_days=artifact.horizon_days,
                artifact_id=artifact.id,
                activated_by_id=user.id,
            )
            self.session.add(activation)
        else:
            activation.artifact_id = artifact.id
            activation.activated_by_id = user.id
            activation.activated_at = utc_now()
        self.session.add(
            AuditEvent(
                actor_id=user.id,
                action="model.artifact_activated",
                entity_type="model_artifact",
                entity_id=str(artifact.id),
                payload_json={
                    "source_run_id": artifact.source_run_id,
                    "target": artifact.target,
                    "horizon_days": artifact.horizon_days,
                },
            )
        )
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            concurrent = self.repository.activation(
                target=artifact.target,
                horizon_days=artifact.horizon_days,
                for_update=True,
            )
            if concurrent is None:
                raise
            concurrent.artifact_id = artifact.id
            concurrent.activated_by_id = user.id
            concurrent.activated_at = utc_now()
            self.session.add(
                AuditEvent(
                    actor_id=user.id,
                    action="model.artifact_activated",
                    entity_type="model_artifact",
                    entity_id=str(artifact.id),
                    payload_json={
                        "source_run_id": artifact.source_run_id,
                        "target": artifact.target,
                        "horizon_days": artifact.horizon_days,
                        "concurrent_retry": True,
                    },
                )
            )
            self.session.commit()
        persisted = self.repository.get_artifact(artifact.id)
        assert persisted is not None
        return self._response(persisted)

    def active(self, *, target: str, horizon_days: int) -> ModelArtifactResponse:
        activation = self.repository.activation(
            target=target,
            horizon_days=horizon_days,
        )
        if activation is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="ACTIVE_MODEL_NOT_FOUND",
                message="An active model was not found",
            )
        artifact = self.repository.get_artifact(activation.artifact_id)
        assert artifact is not None
        return self._response(artifact)

    @classmethod
    def _validate_selection(cls, selection: ModelSelection) -> None:
        if selection.status != ModelSelectionStatus.HOLDOUT_SUCCEEDED.value:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="HOLDOUT_EVALUATION_REQUIRED",
                message="The sealed holdout must succeed before final training",
            )
        run = selection.selected_run
        if run.model_code not in cls.SUPPORTED_MODEL_CODES:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="FINAL_TRAIN_MODEL_UNSUPPORTED",
                message="Final artifact training supports selected M3 or M4 only",
            )
        expected_schema = (
            DECOMPOSITION_FEATURE_SCHEMA_HASH
            if run.model_code == "M3"
            else ENSEMBLE_FEATURE_SCHEMA_HASH
        )
        if (
            run.config_json.get("model_version")
            != BacktestService.MODEL_VERSIONS[run.model_code]
            or run.config_json.get("feature_schema_hash")
            != expected_schema
        ):
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="SELECTED_MODEL_VERSION_OBSOLETE",
                message="The selected model or feature schema is obsolete",
            )

    @classmethod
    def _training_key(cls, selection: ModelSelection) -> str:
        run = selection.selected_run
        payload = {
            "selection_key": selection.selection_key,
            "source_run_id": run.id,
            "model_version": run.config_json.get("model_version"),
            "feature_schema_hash": run.config_json.get("feature_schema_hash"),
            "fit_policy_version": cls.FIT_POLICY_VERSION,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return sha256(canonical.encode("utf-8")).hexdigest()

    def _expire_stale_artifacts(self) -> None:
        stale = self.repository.stale_artifacts(
            utc_now() - self.TRAIN_TIMEOUT,
            model_codes=self.SUPPORTED_MODEL_CODES,
        )
        if not stale:
            return
        for artifact in stale:
            artifact.status = ModelArtifactStatus.FAILED.value
            artifact.error_json = {
                "code": "STALE_FINAL_TRAIN",
                "message": "The worker did not finish final training in time",
                "stage": "worker",
            }
            artifact.completed_at = utc_now()
        self.session.commit()

    @staticmethod
    def _model_config(config: dict, prefix: str) -> dict[str, int | float]:
        return {
            "n_estimators": int(config[f"{prefix}_n_estimators"]),
            "learning_rate": float(config[f"{prefix}_learning_rate"]),
            "num_leaves": int(config[f"{prefix}_num_leaves"]),
            "max_depth": int(config[f"{prefix}_max_depth"]),
            "min_child_samples": int(config[f"{prefix}_min_child_samples"]),
            "seed": int(config[f"{prefix}_seed"]),
        }

    def _response(self, artifact: ModelArtifact) -> ModelArtifactResponse:
        return ModelArtifactResponse(
            id=artifact.id,
            status=artifact.status,
            selection_id=artifact.selection_id,
            source_run_id=artifact.source_run_id,
            model_code=artifact.model_code,
            dataset_fingerprint=artifact.dataset_fingerprint,
            snapshot_id=artifact.snapshot_id,
            target=artifact.target,
            horizon_days=artifact.horizon_days,
            fit_policy_version=artifact.fit_policy_version,
            training_as_of=artifact.training_as_of,
            label_cutoff=artifact.label_cutoff,
            artifact_path=artifact.artifact_path,
            artifact_sha256=artifact.artifact_sha256,
            metadata=artifact.metadata_json,
            is_active=(
                self.repository.activation_for_artifact(artifact.id) is not None
            ),
            job_id=artifact.job_id,
            error=artifact.error_json,
            created_at=artifact.created_at,
            started_at=artifact.started_at,
            completed_at=artifact.completed_at,
        )
