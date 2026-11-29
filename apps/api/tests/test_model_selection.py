from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import create_access_token
from app.db.base import utc_now
from app.db.models import (
    BacktestFold,
    DatasetSnapshot,
    DatasetSnapshotStatus,
    ModelRun,
    ModelRunStatus,
    ModelSelectionStatus,
    User,
    UserRole,
)
from app.modules.backtests.schemas import ModelSelectionRequest
from app.modules.backtests.features.direct_decomposition import (
    DECOMPOSITION_FEATURE_SCHEMA_HASH,
)
from app.modules.backtests.queue import get_backtest_dispatcher
from app.modules.backtests.selection_service import ModelSelectionService
from app.modules.backtests.types import HoldoutResult, MetricSet
from app.modules.datasets.fingerprint import REQUIRED_DATASET_TYPES


class FakeDispatcher:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.selection_ids: list[int] = []

    def enqueue(self, run_id: int) -> str:
        return f"job-{run_id}"

    def enqueue_holdout(self, selection_id: int) -> str:
        if self.fail:
            raise RuntimeError("redis unavailable")
        self.selection_ids.append(selection_id)
        return f"holdout-{selection_id}"


def seed_candidates(
    session: Session,
    *,
    statuses: dict[str, str] | None = None,
) -> tuple[User, list[ModelRun]]:
    user = User(
        email="selection@example.com",
        password_hash="hash",
        role=UserRole.ADMIN.value,
    )
    snapshot = DatasetSnapshot(
        fingerprint="f" * 64,
        status=DatasetSnapshotStatus.READY.value,
        source_checksums={name: "a" * 64 for name in REQUIRED_DATASET_TYPES},
        rules_version="daily-sales-v2",
        quality_policy_version="olist-ml-quality-v1",
        source_timezone="source-local-brazil",
        maturity_days=30,
        source_min_date=date(2020, 1, 1),
        source_max_date=date(2021, 12, 31),
        mature_until=date(2021, 10, 2),
        quality_report={},
        completed_at=datetime(2022, 1, 1),
    )
    session.add_all([user, snapshot])
    session.flush()
    metrics = {
        "M0": 31.17,
        "M1": 38.90,
        "M2": 24.34,
        "M3": 22.1488,
        "M4": 22.1488,
    }
    versions = {
        "M0": "seasonal-naive-v2-asof",
        "M1": "sarima-v2-asof",
        "M2": "lightgbm-direct-v3-scaled-stable",
        "M3": "orders-aov-v2-decomposition",
        "M4": "weighted-ensemble-v1-validation-grid",
    }
    runs: list[ModelRun] = []
    for model_code, wape in metrics.items():
        run = ModelRun(
            snapshot_id=snapshot.id,
            dataset_fingerprint=snapshot.fingerprint,
            model_code=model_code,
            target="revenue",
            horizon_days=30,
            status=(statuses or {}).get(
                model_code, ModelRunStatus.SUCCEEDED.value
            ),
            config_json={
                "model_code": model_code,
                "dataset_fingerprint": snapshot.fingerprint,
                "horizon_days": 30,
                "holdout_days": 90,
                "min_train_days": 365,
                "step_days": 30,
                "season_length": 7,
                "sarima_order": [1, 1, 1],
                "sarima_seasonal_order": [1, 0, 1, 7],
                "sarima_maxiter": 100,
                "m2_n_estimators": 200,
                "m2_learning_rate": 0.05,
                "m2_num_leaves": 15,
                "m2_max_depth": 5,
                "m2_min_child_samples": 20,
                "m2_seed": 42,
                "m3_n_estimators": 200,
                "m3_learning_rate": 0.05,
                "m3_num_leaves": 15,
                "m3_max_depth": 5,
                "m3_min_child_samples": 20,
                "m3_seed": 42,
                "m4_alpha_grid": [0.0, 0.5, 1.0],
                "selected_alpha": 0.0 if model_code == "M4" else None,
                "model_version": versions[model_code],
                "feature_schema_hash": (
                    DECOMPOSITION_FEATURE_SCHEMA_HASH
                    if model_code == "M3"
                    else None
                ),
            },
            experiment_key=(model_code.lower() * 64)[:64],
            metrics_json={
                "mae_mean": wape * 100,
                "mae_std": 1.0,
                "rmse_mean": wape * 120,
                "rmse_std": 1.0,
                "wape_mean": wape,
                "wape_std": 1.0,
            },
            holdout_from=date(2021, 7, 5),
            holdout_to=date(2021, 10, 2),
            created_by_id=user.id,
            completed_at=utc_now(),
        )
        session.add(run)
        session.flush()
        if run.status == ModelRunStatus.SUCCEEDED.value:
            for fold_no in range(1, 4):
                test_from = date(2021, 3, 1) + timedelta(
                    days=(fold_no - 1) * 30
                )
                session.add(
                    BacktestFold(
                        run_id=run.id,
                        fold_no=fold_no,
                        origin_date=test_from - timedelta(days=1),
                        train_from=date(2020, 1, 1),
                        train_to=test_from - timedelta(days=31),
                        test_from=test_from,
                        test_to=test_from + timedelta(days=29),
                        mae=Decimal(str(wape * 100)),
                        rmse=Decimal(str(wape * 120)),
                        wape=Decimal(str(wape)),
                        actual_sum=Decimal("100000"),
                        prediction_sum=Decimal("95000"),
                        predictions_json=[
                            {
                                "date": test_from.isoformat(),
                                "actual": 100000.0,
                                "predicted": 95000.0,
                            }
                        ],
                    )
                )
        runs.append(run)
    session.commit()
    return user, runs


def test_selection_ranks_comparable_runs_and_prefers_simpler_tie(
    db_session: Session,
) -> None:
    user, runs = seed_candidates(db_session)
    service = ModelSelectionService(db_session)

    first = service.select(
        ModelSelectionRequest(run_ids=[run.id for run in runs]), user
    )
    second = service.select(
        ModelSelectionRequest(run_ids=[run.id for run in reversed(runs)]), user
    )

    assert first.id == second.id
    assert first.selected_model_code == "M3"
    assert first.reason["tie_run_ids"] == [runs[3].id, runs[4].id]
    assert first.reason["tie_threshold"] == 0.1
    assert first.excluded == []
    assert [row["model_code"] for row in first.ranking[:2]] == ["M3", "M4"]
    assert sum(bool(row["selected"]) for row in first.ranking) == 1


def test_selection_excludes_failed_model(db_session: Session) -> None:
    user, runs = seed_candidates(
        db_session, statuses={"M1": ModelRunStatus.FAILED.value}
    )

    selection = ModelSelectionService(db_session).select(
        ModelSelectionRequest(run_ids=[run.id for run in runs]), user
    )

    assert selection.selected_model_code == "M3"
    assert selection.excluded == [
        {
            "model_code": "M1",
            "run_id": runs[1].id,
            "reason": "status_failed",
        }
    ]
    assert all(row["model_code"] != "M1" for row in selection.ranking)


def test_selection_refuses_mismatched_fold_policy(db_session: Session) -> None:
    user, runs = seed_candidates(db_session)
    runs[4].folds[0].test_to += timedelta(days=1)
    db_session.commit()

    with pytest.raises(AppError) as error:
        ModelSelectionService(db_session).select(
            ModelSelectionRequest(run_ids=[run.id for run in runs]), user
        )

    assert error.value.code == "MODEL_RUNS_NOT_COMPARABLE"


def test_holdout_lifecycle_is_idempotent_and_cannot_succeed_twice(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, runs = seed_candidates(db_session)
    service = ModelSelectionService(db_session)
    selection = service.select(
        ModelSelectionRequest(run_ids=[run.id for run in runs]), user
    )
    dispatcher = FakeDispatcher()
    queued = service.enqueue_holdout(selection.id, user, dispatcher)
    duplicate = service.enqueue_holdout(selection.id, user, dispatcher)
    assert queued.status == ModelSelectionStatus.HOLDOUT_QUEUED.value
    assert duplicate.id == queued.id
    assert dispatcher.selection_ids == [selection.id]

    result = HoldoutResult(
        metrics=MetricSet(
            mae=10.0,
            rmse=12.0,
            wape=5.0,
            actual_sum=1000.0,
            prediction_sum=990.0,
        ),
        predictions=[
            {"date": "2021-07-05", "actual": 100.0, "predicted": 99.0}
        ],
        holdout_from=date(2021, 7, 5),
        holdout_to=date(2021, 10, 2),
    )
    monkeypatch.setattr(
        "app.modules.backtests.selection_service.evaluate_temporal_holdout",
        lambda *args, **kwargs: result,
    )
    completed = service.execute_holdout(selection.id)

    assert completed.status == ModelSelectionStatus.HOLDOUT_SUCCEEDED.value
    assert completed.holdout_evaluated is True
    assert completed.holdout_metrics is not None
    assert completed.holdout_metrics.wape == 5.0
    assert len(completed.holdout_predictions) == 1
    with pytest.raises(AppError) as error:
        service.enqueue_holdout(selection.id, user, dispatcher)
    assert error.value.code == "HOLDOUT_ALREADY_EVALUATED"


def test_failed_and_stale_holdout_can_be_retried(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, runs = seed_candidates(db_session)
    service = ModelSelectionService(db_session)
    selection = service.select(
        ModelSelectionRequest(run_ids=[run.id for run in runs]), user
    )
    dispatcher = FakeDispatcher()
    service.enqueue_holdout(selection.id, user, dispatcher)
    monkeypatch.setattr(
        "app.modules.backtests.selection_service.evaluate_temporal_holdout",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("fit failed")),
    )

    with pytest.raises(RuntimeError, match="fit failed"):
        service.execute_holdout(selection.id)
    failed = service.get(selection.id)
    assert failed.status == ModelSelectionStatus.HOLDOUT_FAILED.value
    assert failed.error is not None
    assert failed.error["code"] == "HOLDOUT_EVALUATION_FAILED"
    retried = service.enqueue_holdout(selection.id, user, dispatcher)
    assert retried.status == ModelSelectionStatus.HOLDOUT_QUEUED.value

    persisted = service.repository.get_selection(selection.id)
    assert persisted is not None
    persisted.status = ModelSelectionStatus.HOLDOUT_RUNNING.value
    persisted.holdout_started_at = utc_now() - timedelta(minutes=66)
    db_session.commit()
    stale = service.get(selection.id)
    assert stale.status == ModelSelectionStatus.HOLDOUT_FAILED.value

    persisted.status = ModelSelectionStatus.HOLDOUT_QUEUED.value
    persisted.holdout_started_at = utc_now() - timedelta(minutes=66)
    db_session.commit()
    stale_queued = service.get(selection.id)
    assert stale_queued.status == ModelSelectionStatus.HOLDOUT_FAILED.value
    assert stale_queued.error["code"] == "STALE_HOLDOUT_EVALUATION"
    assert stale.error is not None
    assert stale.error["code"] == "STALE_HOLDOUT_EVALUATION"


def test_holdout_queue_failure_is_persisted_and_retryable(
    db_session: Session,
) -> None:
    user, runs = seed_candidates(db_session)
    service = ModelSelectionService(db_session)
    selection = service.select(
        ModelSelectionRequest(run_ids=[run.id for run in runs]), user
    )

    with pytest.raises(AppError) as error:
        service.enqueue_holdout(selection.id, user, FakeDispatcher(fail=True))

    assert error.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    failed = service.get(selection.id)
    assert failed.status == ModelSelectionStatus.HOLDOUT_FAILED.value
    assert failed.error is not None
    assert failed.error["code"] == "HOLDOUT_QUEUE_UNAVAILABLE"


def test_selection_api_allows_only_admin_to_open_holdout(
    client: TestClient,
    db_session: Session,
) -> None:
    admin, runs = seed_candidates(db_session)
    manager = User(
        email="manager-selection@example.com",
        password_hash="hash",
        role=UserRole.MANAGER.value,
    )
    db_session.add(manager)
    db_session.commit()
    dispatcher = FakeDispatcher()
    client.app.dependency_overrides[get_backtest_dispatcher] = lambda: dispatcher
    admin_headers = {
        "Authorization": f"Bearer {create_access_token(admin.id, admin.role)}"
    }
    manager_headers = {
        "Authorization": f"Bearer {create_access_token(manager.id, manager.role)}"
    }

    created = client.post(
        "/api/v1/models/selections",
        headers=admin_headers,
        json={"run_ids": [run.id for run in runs]},
    )
    assert created.status_code == 201, created.text
    selection_id = created.json()["id"]

    forbidden = client.post(
        f"/api/v1/models/selections/{selection_id}/holdout",
        headers=manager_headers,
    )
    queued = client.post(
        f"/api/v1/models/selections/{selection_id}/holdout",
        headers=admin_headers,
    )
    fetched = client.get(
        f"/api/v1/models/selections/{selection_id}",
        headers=manager_headers,
    )

    assert forbidden.status_code == 403
    assert queued.status_code == 202, queued.text
    assert queued.json()["status"] == "holdout_queued"
    assert fetched.status_code == 200
    assert dispatcher.selection_ids == [selection_id]
