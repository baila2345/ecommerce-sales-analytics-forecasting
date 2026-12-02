from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import create_access_token
from app.db.base import utc_now
from app.db.models import ModelArtifactStatus, ModelSelectionStatus, User, UserRole
from app.modules.backtests.artifact_store import ArtifactStore, StoredArtifact
from app.modules.backtests.datasets import RevenueAsOfIndex
from app.modules.backtests.models.orders_aov_artifact import (
    OrdersAovArtifact,
    OrdersAovFitResult,
    fit_orders_aov_artifact,
)
from app.modules.backtests.models.ensemble import ENSEMBLE_FEATURE_SCHEMA_HASH
from app.modules.backtests.models.weighted_ensemble_artifact import (
    WeightedEnsembleArtifact,
    WeightedEnsembleFitResult,
)
from app.modules.backtests.queue import get_backtest_dispatcher
from app.modules.backtests.schemas import ModelSelectionRequest
from app.modules.backtests.selection_service import ModelSelectionService
from app.modules.backtests.training_service import ModelTrainingService
from app.modules.backtests.types import BacktestDataset, RevenueEvent, SeriesPoint
from test_model_selection import seed_candidates


class TrainDispatcher:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.artifact_ids: list[int] = []

    def enqueue(self, run_id: int) -> str:
        return f"backtest-{run_id}"

    def enqueue_holdout(self, selection_id: int) -> str:
        return f"holdout-{selection_id}"

    def enqueue_train(self, artifact_id: int) -> str:
        if self.fail:
            raise RuntimeError("redis unavailable")
        self.artifact_ids.append(artifact_id)
        return f"train-{artifact_id}"


class MemoryArtifactStore:
    def __init__(self, *, verify_error: Exception | None = None) -> None:
        self.verify_error = verify_error

    def write_m3(self, **kwargs) -> StoredArtifact:
        return StoredArtifact(
            relative_path="fingerprint/selection-1/artifact-1",
            sha256="a" * 64,
            metadata={**kwargs["metadata"], "format": "test"},
        )

    def load_m3(self, relative_path: str, expected_sha256: str) -> OrdersAovArtifact:
        return OrdersAovArtifact("orders", "aov", 30)

    def write_m4(self, **kwargs) -> StoredArtifact:
        return StoredArtifact(
            relative_path="fingerprint/selection-1/artifact-1-m4",
            sha256="c" * 64,
            metadata={**kwargs["metadata"], "format": "test-m4"},
        )

    def load_m4(
        self, relative_path: str, expected_sha256: str
    ) -> WeightedEnsembleArtifact:
        return WeightedEnsembleArtifact("direct", "orders", "aov", 7, 0.3)

    def verify(self, relative_path: str, expected_sha256: str) -> str:
        if self.verify_error is not None:
            raise self.verify_error
        return expected_sha256


def selected_for_training(session: Session):
    user, runs = seed_candidates(session)
    selection_response = ModelSelectionService(session).select(
        ModelSelectionRequest(run_ids=[run.id for run in runs]),
        user,
    )
    selection = ModelSelectionService(session).repository.get_selection(
        selection_response.id
    )
    assert selection is not None
    selection.status = ModelSelectionStatus.HOLDOUT_SUCCEEDED.value
    selection.holdout_metrics_json = {
        "mae": 10.0,
        "rmse": 12.0,
        "wape": 5.0,
        "actual_sum": 1000.0,
        "prediction_sum": 990.0,
    }
    session.commit()
    return user, runs[3], selection


def fake_fit(*args, **kwargs) -> OrdersAovFitResult:
    return OrdersAovFitResult(
        artifact=OrdersAovArtifact("orders", "aov", kwargs["horizon_days"]),
        metadata={
            "orders_training_rows": 100,
            "aov_training_rows": 90,
            "verification_prediction_count": kwargs["horizon_days"],
            "verification_max_abs_error": 0.0,
        },
    )


def fake_m4_fit(*args, **kwargs) -> WeightedEnsembleFitResult:
    return WeightedEnsembleFitResult(
        artifact=WeightedEnsembleArtifact(
            "direct", "orders", "aov", kwargs["horizon_days"], kwargs["alpha"]
        ),
        metadata={
            "direct_training_rows": 100,
            "orders_training_rows": 100,
            "aov_training_rows": 90,
            "verification_prediction_count": kwargs["horizon_days"],
            "verification_max_abs_error": 0.0,
        },
    )


def test_final_train_requires_successful_holdout(db_session: Session) -> None:
    user, runs = seed_candidates(db_session)
    selection = ModelSelectionService(db_session).select(
        ModelSelectionRequest(run_ids=[run.id for run in runs]),
        user,
    )
    service = ModelTrainingService(
        db_session,
        TrainDispatcher(),
        MemoryArtifactStore(),
    )

    with pytest.raises(AppError) as error:
        service.enqueue(selection.id, user)

    assert error.value.code == "HOLDOUT_EVALUATION_REQUIRED"


def test_final_train_is_idempotent_and_persists_reproducible_metadata(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, run, selection = selected_for_training(db_session)
    dispatcher = TrainDispatcher()
    service = ModelTrainingService(
        db_session,
        dispatcher,
        MemoryArtifactStore(),
    )
    first = service.enqueue(selection.id, user)
    duplicate = service.enqueue(selection.id, user)
    assert duplicate.id == first.id
    assert dispatcher.artifact_ids == [first.id]

    monkeypatch.setattr(
        "app.modules.backtests.training_service.fit_orders_aov_artifact",
        fake_fit,
    )
    completed = service.execute(first.id)

    assert completed.status == ModelArtifactStatus.SUCCEEDED.value
    assert completed.source_run_id == run.id
    assert completed.training_as_of == date(2021, 11, 1)
    assert completed.label_cutoff == date(2021, 10, 2)
    assert completed.artifact_sha256 == "a" * 64
    assert completed.metadata is not None
    assert completed.metadata["feature_schema_hash"] == run.config_json[
        "feature_schema_hash"
    ]
    assert completed.metadata["holdout_metrics_scope"] == (
        "selected recipe before final refit"
    )
    assert service.latest_for_selection(selection.id).id == completed.id


def test_failed_queue_and_stale_training_can_retry(db_session: Session) -> None:
    user, _run, selection = selected_for_training(db_session)
    unavailable = ModelTrainingService(
        db_session,
        TrainDispatcher(fail=True),
        MemoryArtifactStore(),
    )
    with pytest.raises(AppError) as error:
        unavailable.enqueue(selection.id, user)
    assert error.value.code == "TRAIN_QUEUE_UNAVAILABLE"

    dispatcher = TrainDispatcher()
    service = ModelTrainingService(
        db_session,
        dispatcher,
        MemoryArtifactStore(),
    )
    retried = service.enqueue(selection.id, user)
    assert retried.status == ModelArtifactStatus.QUEUED.value
    persisted = service.repository.get_artifact(retried.id)
    assert persisted is not None
    persisted.started_at = utc_now() - timedelta(minutes=66)
    db_session.commit()

    stale = service.get(retried.id)
    assert stale.status == ModelArtifactStatus.FAILED.value
    assert stale.error["code"] == "STALE_FINAL_TRAIN"


def test_fit_failure_is_persisted_and_retryable(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _run, selection = selected_for_training(db_session)
    dispatcher = TrainDispatcher()
    service = ModelTrainingService(
        db_session,
        dispatcher,
        MemoryArtifactStore(),
    )
    artifact = service.enqueue(selection.id, user)
    monkeypatch.setattr(
        "app.modules.backtests.training_service.fit_orders_aov_artifact",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("fit failed")),
    )

    with pytest.raises(RuntimeError, match="fit failed"):
        service.execute(artifact.id)

    failed = service.get(artifact.id)
    assert failed.status == ModelArtifactStatus.FAILED.value
    assert failed.error["code"] == "FINAL_TRAIN_FAILED"
    retried = service.enqueue(selection.id, user)
    assert retried.id == artifact.id
    assert retried.status == ModelArtifactStatus.QUEUED.value
    assert dispatcher.artifact_ids == [artifact.id, artifact.id]


def test_activation_requires_valid_succeeded_artifact(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, run, selection = selected_for_training(db_session)
    store = MemoryArtifactStore()
    service = ModelTrainingService(db_session, TrainDispatcher(), store)
    artifact = service.enqueue(selection.id, user)
    monkeypatch.setattr(
        "app.modules.backtests.training_service.fit_orders_aov_artifact",
        fake_fit,
    )
    service.execute(artifact.id)

    activated = service.activate_run(run.id, user)
    duplicate = service.activate_run(run.id, user)
    assert activated.is_active is True
    assert duplicate.id == activated.id
    assert service.active(target="revenue", horizon_days=30).id == activated.id

    broken = ModelTrainingService(
        db_session,
        artifact_store=MemoryArtifactStore(
            verify_error=ValueError("checksum mismatch")
        ),
    )
    with pytest.raises(AppError) as error:
        broken.activate_run(run.id, user)
    assert error.value.code == "ARTIFACT_INTEGRITY_FAILED"


def test_m4_artifact_round_trip_preserves_selected_alpha(tmp_path) -> None:
    store = ArtifactStore(tmp_path)
    artifact = WeightedEnsembleArtifact(
        direct_model="direct-model",
        orders_model="orders-model",
        aov_model="aov-model",
        horizon_days=7,
        alpha=0.3,
    )
    stored = store.write_m4(
        artifact_id=3,
        selection_id=2,
        training_key="a" * 64,
        dataset_fingerprint="b" * 64,
        artifact=artifact,
        metadata={"horizon_days": 7, "model_code": "M4"},
    )

    assert store.load_point("M4", stored.relative_path, stored.sha256) == artifact
    (tmp_path / stored.relative_path / "direct.txt").write_text("changed")
    with pytest.raises(ValueError, match="checksum"):
        store.verify(stored.relative_path, stored.sha256)


def test_selected_m4_can_train_and_activate(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, runs = seed_candidates(db_session)
    selected = ModelSelectionService(db_session).select(
        ModelSelectionRequest(run_ids=[run.id for run in runs]), user
    )
    selection = ModelSelectionService(db_session).repository.get_selection(selected.id)
    assert selection is not None
    runs[4].config_json = {
        **runs[4].config_json,
        "feature_schema_hash": ENSEMBLE_FEATURE_SCHEMA_HASH,
    }
    selection.selected_run_id = runs[4].id
    selection.status = ModelSelectionStatus.HOLDOUT_SUCCEEDED.value
    selection.holdout_metrics_json = {"wape": 7.0}
    db_session.commit()
    db_session.expire_all()

    store = MemoryArtifactStore()
    service = ModelTrainingService(db_session, TrainDispatcher(), store)
    queued = service.enqueue(selection.id, user)
    assert queued.model_code == "M4"
    monkeypatch.setattr(
        "app.modules.backtests.training_service.fit_weighted_ensemble_artifact",
        fake_m4_fit,
    )
    completed = service.execute(queued.id)

    assert completed.status == ModelArtifactStatus.SUCCEEDED.value
    assert completed.metadata is not None
    assert completed.metadata["artifact_version"] == "m4-final-v1"
    assert completed.metadata["config"]["alpha"] == 0.0
    assert service.activate_run(runs[4].id, user).is_active is True


def test_training_and_activation_api_roles(
    client: TestClient,
    db_session: Session,
) -> None:
    admin, run, selection = selected_for_training(db_session)
    analyst = User(
        email="analyst-train@example.com",
        password_hash="hash",
        role=UserRole.ANALYST.value,
    )
    manager = User(
        email="manager-train@example.com",
        password_hash="hash",
        role=UserRole.MANAGER.value,
    )
    db_session.add_all([analyst, manager])
    db_session.commit()
    dispatcher = TrainDispatcher()
    client.app.dependency_overrides[get_backtest_dispatcher] = lambda: dispatcher

    analyst_token = create_access_token(analyst.id, analyst.role)
    queued = client.post(
        "/api/v1/models/trains",
        json={"selection_id": selection.id},
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert queued.status_code == 202
    latest = client.get(
        f"/api/v1/models/trains/latest?selection_id={selection.id}",
        headers={"Authorization": f"Bearer {analyst_token}"},
    )
    assert latest.status_code == 200
    assert latest.json()["id"] == queued.json()["id"]
    manager_token = create_access_token(manager.id, manager.role)
    assert client.get(
        f"/api/v1/models/trains/latest?selection_id={selection.id}",
        headers={"Authorization": f"Bearer {manager_token}"},
    ).status_code == 200
    assert client.get(
        "/api/v1/models/trains/latest?selection_id=0",
        headers={"Authorization": f"Bearer {analyst_token}"},
    ).status_code == 422
    assert client.post(
        f"/api/v1/models/runs/{run.id}/activate",
        headers={"Authorization": f"Bearer {manager_token}"},
    ).status_code == 403
    assert client.post(
        f"/api/v1/models/runs/{run.id}/activate",
        headers={"Authorization": f"Bearer {analyst_token}"},
    ).status_code == 403
    admin_token = create_access_token(admin.id, admin.role)
    response = client.post(
        f"/api/v1/models/runs/{run.id}/activate",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "SUCCEEDED_ARTIFACT_REQUIRED"


def test_lightgbm_text_artifact_reloads_same_predictions(tmp_path) -> None:
    start = date(2020, 1, 1)
    training_as_of = start + timedelta(days=259)
    maturity_days = 7
    events: list[RevenueEvent] = []
    actuals: list[SeriesPoint] = []
    for offset in range(253):
        purchase_date = start + timedelta(days=offset)
        daily_value = 0.0
        for order_no in range(5):
            value = 80.0 + (offset % 7) * 3.0 + order_no
            events.append(
                RevenueEvent(
                    purchase_date=purchase_date,
                    delivered_date=purchase_date + timedelta(days=2),
                    value=value,
                )
            )
            daily_value += value
        actuals.append(SeriesPoint(purchase_date, daily_value))
    dataset = BacktestDataset(actuals, events, maturity_days)
    result = fit_orders_aov_artifact(
        dataset,
        training_as_of=training_as_of,
        horizon_days=7,
        n_estimators=50,
        learning_rate=0.05,
        num_leaves=15,
        max_depth=5,
        min_child_samples=20,
        seed=42,
    )
    store = ArtifactStore(tmp_path)
    stored = store.write_m3(
        artifact_id=1,
        selection_id=1,
        training_key="b" * 64,
        dataset_fingerprint="f" * 64,
        artifact=result.artifact,
        metadata={"horizon_days": 7},
    )
    loaded = store.load_m3(stored.relative_path, stored.sha256)
    forecast_dates = [
        training_as_of + timedelta(days=lead_day)
        for lead_day in range(1, 8)
    ]
    index = RevenueAsOfIndex(events)
    original_predictions = result.artifact.forecast(
        dataset, index, training_as_of, forecast_dates
    ).predictions
    loaded_predictions = loaded.forecast(
        dataset, index, training_as_of, forecast_dates
    ).predictions

    assert loaded_predictions == pytest.approx(original_predictions, abs=1e-9)
    assert result.metadata["verification_max_abs_error"] <= 1e-9

    (tmp_path / stored.relative_path / "orders.txt").write_text(
        "tampered",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="checksum"):
        store.verify(stored.relative_path, stored.sha256)
