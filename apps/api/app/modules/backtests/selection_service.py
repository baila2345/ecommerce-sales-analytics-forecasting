from dataclasses import asdict
from datetime import timedelta
from hashlib import sha256
import json

from fastapi import status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.base import utc_now
from app.db.models import (
    AuditEvent,
    ModelRun,
    ModelRunStatus,
    ModelSelection,
    ModelSelectionStatus,
    User,
)
from app.modules.backtests.engine import evaluate_temporal_holdout
from app.modules.backtests.models.base import SeriesModelAdapter, TemporalForecastModel
from app.modules.backtests.models.ensemble import WeightedEnsembleModel
from app.modules.backtests.models.lightgbm_direct import LightGBMDirectModel
from app.modules.backtests.models.orders_aov import OrdersAovModel
from app.modules.backtests.models.sarima import SarimaModel
from app.modules.backtests.models.seasonal_naive import SeasonalNaiveModel
from app.modules.backtests.queue import BacktestDispatcher
from app.modules.backtests.repository import BacktestRepository
from app.modules.backtests.schemas import (
    BacktestRequest,
    FoldMetricsResponse,
    ModelSelectionRequest,
    ModelSelectionResponse,
    PredictionPointResponse,
)


class ModelSelectionService:
    POLICY_VERSION = "validation-wape-v1-tie-0.1"
    WAPE_TIE_THRESHOLD = 0.1
    COMPLEXITY = {"M0": 0, "M1": 1, "M2": 2, "M3": 3, "M4": 4}
    MODEL_CODES = tuple(COMPLEXITY)
    HOLDOUT_TIMEOUT = timedelta(minutes=65)

    def __init__(self, session: Session) -> None:
        self.session = session
        self.repository = BacktestRepository(session)

    def select(
        self, request: ModelSelectionRequest, user: User
    ) -> ModelSelectionResponse:
        self._expire_stale_holdouts()
        runs = self.repository.runs_by_ids(request.run_ids)
        if len(runs) != len(request.run_ids):
            found = {run.id for run in runs}
            missing = sorted(set(request.run_ids) - found)
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="MODEL_RUN_NOT_FOUND",
                message=f"Model runs were not found: {missing}",
            )
        by_code: dict[str, ModelRun] = {}
        for run in runs:
            if run.model_code in by_code:
                raise AppError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="DUPLICATE_MODEL_CANDIDATE",
                    message=f"Only one {run.model_code} run may be selected",
                )
            by_code[run.model_code] = run
        if set(by_code) != set(self.MODEL_CODES):
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="MISSING_MODEL_CANDIDATE",
                message="Selection requires exactly one run for each model M0–M4",
            )

        eligible: list[ModelRun] = []
        excluded: list[dict] = []
        from app.modules.backtests.service import BacktestService

        for model_code in self.MODEL_CODES:
            run = by_code.get(model_code)
            if run is None:
                excluded.append(
                    {"model_code": model_code, "run_id": None, "reason": "missing"}
                )
            elif run.status != ModelRunStatus.SUCCEEDED.value:
                excluded.append(
                    {
                        "model_code": model_code,
                        "run_id": run.id,
                        "reason": f"status_{run.status}",
                    }
                )
            elif run.metrics_json is None or len(run.folds) < 3:
                excluded.append(
                    {
                        "model_code": model_code,
                        "run_id": run.id,
                        "reason": "incomplete_folds_or_metrics",
                    }
                )
            elif (
                run.config_json.get("model_version")
                != BacktestService.MODEL_VERSIONS[model_code]
            ):
                excluded.append(
                    {
                        "model_code": model_code,
                        "run_id": run.id,
                        "reason": "obsolete_model_version",
                    }
                )
            else:
                eligible.append(run)
        if len(eligible) < 2:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="INSUFFICIENT_ELIGIBLE_MODELS",
                message="At least two complete successful models are required",
            )
        self._validate_comparable(eligible)

        ranking, winner, reason = self._rank(eligible)
        selection_key = self._selection_key(runs)
        existing = self.repository.selection_by_key(selection_key)
        if existing is not None:
            return self._response(existing)

        selection = ModelSelection(
            selection_key=selection_key,
            snapshot_id=winner.snapshot_id,
            dataset_fingerprint=winner.dataset_fingerprint,
            target=winner.target,
            horizon_days=winner.horizon_days,
            selected_run_id=winner.id,
            candidate_run_ids_json=sorted(request.run_ids),
            ranking_json=ranking,
            excluded_json=excluded,
            reason_json=reason,
            policy_version=self.POLICY_VERSION,
            status=ModelSelectionStatus.SELECTED.value,
            holdout_from=winner.holdout_from,
            holdout_to=winner.holdout_to,
            created_by_id=user.id,
        )
        self.session.add(selection)
        try:
            self.session.flush()
            self.session.add(
                AuditEvent(
                    actor_id=user.id,
                    action="model.selection_created",
                    entity_type="model_selection",
                    entity_id=str(selection.id),
                    payload_json={
                        "selected_run_id": winner.id,
                        "selected_model_code": winner.model_code,
                        "dataset_fingerprint": winner.dataset_fingerprint,
                        "policy_version": self.POLICY_VERSION,
                    },
                )
            )
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            existing = self.repository.selection_by_key(selection_key)
            if existing is None:
                raise
            return self._response(existing)
        persisted = self.repository.get_selection(selection.id)
        assert persisted is not None
        return self._response(persisted)

    def get(self, selection_id: int) -> ModelSelectionResponse:
        self._expire_stale_holdouts()
        selection = self.repository.get_selection(selection_id)
        if selection is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="MODEL_SELECTION_NOT_FOUND",
                message="Model selection was not found",
            )
        return self._response(selection)

    def latest(
        self,
        *,
        dataset_fingerprint: str,
        horizon_days: int,
        holdout_days: int,
        min_train_days: int,
        step_days: int,
    ) -> ModelSelectionResponse:
        self._expire_stale_holdouts()
        selection = self.repository.latest_selection(
            dataset_fingerprint=dataset_fingerprint,
            horizon_days=horizon_days,
            holdout_days=holdout_days,
            min_train_days=min_train_days,
            step_days=step_days,
        )
        if selection is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="MODEL_SELECTION_NOT_FOUND",
                message="Model selection was not found",
            )
        return self._response(selection)

    def enqueue_holdout(
        self,
        selection_id: int,
        user: User,
        dispatcher: BacktestDispatcher,
    ) -> ModelSelectionResponse:
        self._expire_stale_holdouts()
        selection = self.repository.get_selection(selection_id, for_update=True)
        if selection is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="MODEL_SELECTION_NOT_FOUND",
                message="Model selection was not found",
            )
        if selection.status == ModelSelectionStatus.HOLDOUT_SUCCEEDED.value:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="HOLDOUT_ALREADY_EVALUATED",
                message="This sealed holdout has already been evaluated",
            )
        if selection.status in (
            ModelSelectionStatus.HOLDOUT_QUEUED.value,
            ModelSelectionStatus.HOLDOUT_RUNNING.value,
        ):
            return self._response(selection)
        selection.status = ModelSelectionStatus.HOLDOUT_QUEUED.value
        selection.error_json = None
        selection.job_id = None
        # This timestamp covers both queue wait and execution so a lost queued
        # job cannot remain pending forever. The worker refreshes it on start.
        selection.holdout_started_at = utc_now()
        selection.holdout_completed_at = None
        self.session.commit()
        try:
            selection.job_id = dispatcher.enqueue_holdout(selection.id)
            self.session.commit()
        except Exception as exc:
            self.session.rollback()
            failed = self.repository.get_selection(selection.id)
            assert failed is not None
            failed.status = ModelSelectionStatus.HOLDOUT_FAILED.value
            failed.error_json = {
                "code": "HOLDOUT_QUEUE_UNAVAILABLE",
                "message": str(exc),
                "stage": "enqueue",
            }
            failed.holdout_completed_at = utc_now()
            self.session.commit()
            raise AppError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="HOLDOUT_QUEUE_UNAVAILABLE",
                message="The holdout worker queue is unavailable",
            ) from exc
        self.session.add(
            AuditEvent(
                actor_id=user.id,
                action="model.holdout_opened",
                entity_type="model_selection",
                entity_id=str(selection.id),
                payload_json={"selected_run_id": selection.selected_run_id},
            )
        )
        self.session.commit()
        persisted = self.repository.get_selection(selection.id)
        assert persisted is not None
        return self._response(persisted)

    def execute_holdout(self, selection_id: int) -> ModelSelectionResponse:
        selection = self.repository.get_selection(selection_id)
        if selection is None:
            raise ValueError(f"Model selection {selection_id} was not found")
        if selection.status == ModelSelectionStatus.HOLDOUT_SUCCEEDED.value:
            return self._response(selection)
        if selection.status != ModelSelectionStatus.HOLDOUT_QUEUED.value:
            raise ValueError(
                f"Selection {selection_id} cannot start from {selection.status}"
            )
        selection.status = ModelSelectionStatus.HOLDOUT_RUNNING.value
        selection.holdout_started_at = utc_now()
        selection.error_json = None
        self.session.commit()
        try:
            run = selection.selected_run
            request = BacktestRequest.model_validate(run.config_json)
            from app.modules.backtests.service import BacktestService

            if (
                run.config_json.get("model_version")
                != BacktestService.MODEL_VERSIONS[run.model_code]
            ):
                raise ValueError("Selected run uses an obsolete model version")
            dataset = self.repository.backtest_dataset(run.snapshot_id)
            result = evaluate_temporal_holdout(
                dataset,
                model=self._model_for_holdout(run, request),
                horizon_days=request.horizon_days,
                holdout_days=request.holdout_days,
                min_train_days=request.min_train_days,
            )
            if (
                result.holdout_from != selection.holdout_from
                or result.holdout_to != selection.holdout_to
            ):
                raise ValueError("Evaluated holdout range does not match selection")
            selection.holdout_metrics_json = asdict(result.metrics)
            selection.holdout_predictions_json = result.predictions
            selection.status = ModelSelectionStatus.HOLDOUT_SUCCEEDED.value
            selection.holdout_completed_at = utc_now()
            self.session.add(
                AuditEvent(
                    actor_id=selection.created_by_id,
                    action="model.holdout_completed",
                    entity_type="model_selection",
                    entity_id=str(selection.id),
                    payload_json={
                        "selected_run_id": run.id,
                        "selected_model_code": run.model_code,
                        "prediction_count": len(result.predictions),
                    },
                )
            )
            self.session.commit()
        except Exception as exc:
            self.session.rollback()
            failed = self.repository.get_selection(selection_id)
            assert failed is not None
            failed.status = ModelSelectionStatus.HOLDOUT_FAILED.value
            failed.error_json = {
                "code": "HOLDOUT_EVALUATION_FAILED",
                "message": str(exc),
                "stage": "evaluation",
                "error_type": type(exc).__name__,
            }
            failed.holdout_completed_at = utc_now()
            self.session.commit()
            raise
        persisted = self.repository.get_selection(selection_id)
        assert persisted is not None
        return self._response(persisted)

    @classmethod
    def _rank(
        cls, runs: list[ModelRun]
    ) -> tuple[list[dict], ModelRun, dict]:
        all_wape_null = all(run.metrics_json["wape_mean"] is None for run in runs)
        any_wape_null = any(run.metrics_json["wape_mean"] is None for run in runs)
        if any_wape_null and not all_wape_null:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="INCONSISTENT_EVALUATION_POLICY",
                message="Comparable runs must use the same WAPE null policy",
            )
        metric_name = "mae_mean" if all_wape_null else "wape_mean"
        sorted_runs = sorted(
            runs,
            key=lambda run: (
                float(run.metrics_json[metric_name]),
                cls.COMPLEXITY[run.model_code],
            ),
        )
        best_metric = float(sorted_runs[0].metrics_json[metric_name])
        threshold = 0.0 if all_wape_null else cls.WAPE_TIE_THRESHOLD
        tied = [
            run
            for run in sorted_runs
            if float(run.metrics_json[metric_name]) <= best_metric + threshold
        ]
        winner = min(tied, key=lambda run: cls.COMPLEXITY[run.model_code])
        ranking = [
            {
                "rank": index + 1,
                "run_id": run.id,
                "model_code": run.model_code,
                "mae_mean": float(run.metrics_json["mae_mean"]),
                "rmse_mean": float(run.metrics_json["rmse_mean"]),
                "wape_mean": (
                    float(run.metrics_json["wape_mean"])
                    if run.metrics_json["wape_mean"] is not None
                    else None
                ),
                "fold_count": len(run.folds),
                "selected": run.id == winner.id,
            }
            for index, run in enumerate(sorted_runs)
        ]
        reason = {
            "metric": metric_name,
            "best_metric": best_metric,
            "selected_metric": float(winner.metrics_json[metric_name]),
            "tie_threshold": threshold,
            "tie_run_ids": [run.id for run in tied],
            "rule": (
                "lowest validation metric; prefer simpler model within tie threshold"
            ),
        }
        return ranking, winner, reason

    @staticmethod
    def _validate_comparable(runs: list[ModelRun]) -> None:
        reference = runs[0]
        reference_config = reference.config_json
        common = (
            reference.snapshot_id,
            reference.dataset_fingerprint,
            reference.target,
            reference.horizon_days,
            reference.holdout_from,
            reference.holdout_to,
            int(reference_config["holdout_days"]),
            int(reference_config["min_train_days"]),
            int(reference_config["step_days"]),
        )
        fold_signature = [
            (
                fold.fold_no,
                fold.origin_date,
                fold.train_from,
                fold.train_to,
                fold.test_from,
                fold.test_to,
                float(fold.actual_sum),
                tuple(
                    (point["date"], float(point["actual"]))
                    for point in fold.predictions_json
                ),
            )
            for fold in reference.folds
        ]
        for run in runs[1:]:
            config = run.config_json
            candidate_common = (
                run.snapshot_id,
                run.dataset_fingerprint,
                run.target,
                run.horizon_days,
                run.holdout_from,
                run.holdout_to,
                int(config["holdout_days"]),
                int(config["min_train_days"]),
                int(config["step_days"]),
            )
            candidate_folds = [
                (
                    fold.fold_no,
                    fold.origin_date,
                    fold.train_from,
                    fold.train_to,
                    fold.test_from,
                    fold.test_to,
                    float(fold.actual_sum),
                    tuple(
                        (point["date"], float(point["actual"]))
                        for point in fold.predictions_json
                    ),
                )
                for fold in run.folds
            ]
            if candidate_common != common or candidate_folds != fold_signature:
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="MODEL_RUNS_NOT_COMPARABLE",
                    message=(
                        "All eligible models must share fingerprint, holdout, "
                        "fold policy, fold dates, and actual values"
                    ),
                )

    @classmethod
    def _selection_key(cls, runs: list[ModelRun]) -> str:
        payload = {
            "policy_version": cls.POLICY_VERSION,
            "candidates": [
                {
                    "run_id": run.id,
                    "experiment_key": run.experiment_key,
                    "status": run.status,
                }
                for run in sorted(runs, key=lambda candidate: candidate.id)
            ],
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _model_for_holdout(
        run: ModelRun, request: BacktestRequest
    ) -> TemporalForecastModel:
        if request.model_code == "M0":
            return SeriesModelAdapter(
                SeasonalNaiveModel(season_length=request.season_length)
            )
        if request.model_code == "M1":
            return SeriesModelAdapter(
                SarimaModel(
                    order=request.sarima_order,
                    seasonal_order=request.sarima_seasonal_order,
                    maxiter=request.sarima_maxiter,
                )
            )
        direct = LightGBMDirectModel(
            n_estimators=request.m2_n_estimators,
            learning_rate=request.m2_learning_rate,
            num_leaves=request.m2_num_leaves,
            max_depth=request.m2_max_depth,
            min_child_samples=request.m2_min_child_samples,
            seed=request.m2_seed,
        )
        if request.model_code == "M2":
            return direct
        decomposition = OrdersAovModel(
            n_estimators=request.m3_n_estimators,
            learning_rate=request.m3_learning_rate,
            num_leaves=request.m3_num_leaves,
            max_depth=request.m3_max_depth,
            min_child_samples=request.m3_min_child_samples,
            seed=request.m3_seed,
        )
        if request.model_code == "M3":
            return decomposition
        alpha = run.config_json.get("selected_alpha")
        if alpha is None:
            raise ValueError("M4 selected alpha is missing")
        return WeightedEnsembleModel(direct, decomposition, float(alpha))

    def _expire_stale_holdouts(self) -> None:
        stale = self.repository.stale_holdout_selections(
            utc_now() - self.HOLDOUT_TIMEOUT
        )
        if not stale:
            return
        for selection in stale:
            selection.status = ModelSelectionStatus.HOLDOUT_FAILED.value
            selection.error_json = {
                "code": "STALE_HOLDOUT_EVALUATION",
                "message": "The worker did not finish holdout evaluation in time",
                "stage": "worker",
            }
            selection.holdout_completed_at = utc_now()
        self.session.commit()

    @staticmethod
    def _response(selection: ModelSelection) -> ModelSelectionResponse:
        metrics = selection.holdout_metrics_json
        succeeded = selection.status == ModelSelectionStatus.HOLDOUT_SUCCEEDED.value
        return ModelSelectionResponse(
            id=selection.id,
            status=selection.status,
            selection_key=selection.selection_key,
            dataset_fingerprint=selection.dataset_fingerprint,
            snapshot_id=selection.snapshot_id,
            target=selection.target,
            horizon_days=selection.horizon_days,
            selected_run_id=selection.selected_run_id,
            selected_model_code=selection.selected_run.model_code,
            candidate_run_ids=selection.candidate_run_ids_json,
            ranking=selection.ranking_json,
            excluded=selection.excluded_json,
            reason=selection.reason_json,
            policy_version=selection.policy_version,
            holdout_from=selection.holdout_from,
            holdout_to=selection.holdout_to,
            holdout_evaluated=succeeded,
            holdout_metrics=(
                FoldMetricsResponse(**metrics) if succeeded and metrics else None
            ),
            holdout_predictions=(
                [
                    PredictionPointResponse(**point)
                    for point in selection.holdout_predictions_json or []
                ]
                if succeeded
                else []
            ),
            job_id=selection.job_id,
            error=selection.error_json,
            created_at=selection.created_at,
            holdout_started_at=selection.holdout_started_at,
            holdout_completed_at=selection.holdout_completed_at,
        )
