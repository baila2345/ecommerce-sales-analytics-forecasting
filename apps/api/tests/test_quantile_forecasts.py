from datetime import date, timedelta

import pytest
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.models import ModelArtifactStatus
from app.modules.backtests.artifact_store import ArtifactStore, StoredArtifact
from app.modules.backtests.models.quantile_lightgbm import (
    QuantileFitResult,
    QuantileLightGBMArtifact,
    fit_quantile_artifact,
)
from app.modules.backtests.quantile_service import QuantileTrainingService
from app.modules.backtests.service import BacktestService
from app.modules.backtests.training_service import ModelTrainingService
from app.modules.backtests.datasets import RevenueAsOfIndex
from app.modules.backtests.types import (
    BacktestDataset,
    ForecastOutput,
    RevenueEvent,
    SeriesPoint,
)
from app.modules.forecasts.schemas import ForecastCreateRequest
from app.modules.forecasts.service import ForecastService
from test_model_training import MemoryArtifactStore, TrainDispatcher, fake_fit, selected_for_training


class FullDispatcher(TrainDispatcher):
    def enqueue_quantile(self, artifact_id: int) -> str:
        if self.fail:
            raise RuntimeError("redis unavailable")
        self.artifact_ids.append(artifact_id)
        return f"quantile-{artifact_id}"

    def enqueue_forecast(self, batch_id: int) -> str:
        if self.fail:
            raise RuntimeError("redis unavailable")
        self.artifact_ids.append(batch_id)
        return f"forecast-{batch_id}"


class FullMemoryStore(MemoryArtifactStore):
    def write_quantile(self, **kwargs) -> StoredArtifact:
        return StoredArtifact(
            relative_path="fingerprint/selection-1/interval-2",
            sha256="b" * 64,
            metadata={**kwargs["metadata"], "format": "test"},
        )

    def load_quantile(self, *args) -> QuantileLightGBMArtifact:
        return QuantileLightGBMArtifact("p10", "p50", "p90", 30)

    def load_point(self, model_code: str, *args):
        if model_code != "M3":
            raise ValueError(f"Unsupported test point model: {model_code}")
        return self.load_m3(*args)


def _point_artifact(session: Session, monkeypatch: pytest.MonkeyPatch):
    user, run, selection = selected_for_training(session)
    store = FullMemoryStore()
    service = ModelTrainingService(session, FullDispatcher(), store)
    queued = service.enqueue(selection.id, user)
    monkeypatch.setattr(
        "app.modules.backtests.training_service.fit_orders_aov_artifact", fake_fit
    )
    service.execute(queued.id)
    service.activate_run(run.id, user)
    return user, selection, store


def test_quantile_requires_point_artifact_and_is_idempotent(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, _run, selection = selected_for_training(db_session)
    with pytest.raises(AppError) as error:
        QuantileTrainingService(
            db_session, FullDispatcher(), FullMemoryStore()
        ).enqueue(selection.id, user)
    assert error.value.code == "POINT_ARTIFACT_REQUIRED"

    # Recreate in a clean session fixture state by training the missing point artifact.
    point_service = ModelTrainingService(
        db_session, FullDispatcher(), FullMemoryStore()
    )
    point = point_service.enqueue(selection.id, user)
    monkeypatch.setattr(
        "app.modules.backtests.training_service.fit_orders_aov_artifact", fake_fit
    )
    point_service.execute(point.id)
    dispatcher = FullDispatcher()
    service = QuantileTrainingService(db_session, dispatcher, FullMemoryStore())
    first = service.enqueue(selection.id, user)
    duplicate = service.enqueue(selection.id, user)
    assert first.id == duplicate.id
    assert first.source_run_id != selection.selected_run_id
    assert dispatcher.artifact_ids == [first.id]
    persisted = service.repository.get_artifact(first.id)
    assert persisted is not None
    persisted.started_at = persisted.started_at - timedelta(minutes=66)
    db_session.commit()
    stale = service.get(first.id)
    assert stale.status == ModelArtifactStatus.FAILED.value
    assert stale.error["code"] == "STALE_QUANTILE_TRAIN"


def test_quantile_activation_and_forecast_lifecycle(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, selection, store = _point_artifact(db_session, monkeypatch)
    dispatcher = FullDispatcher()
    quantiles = QuantileTrainingService(db_session, dispatcher, store)
    queued = quantiles.enqueue(selection.id, user)

    point = {
        "date": "2021-01-01", "actual": 100.0, "predicted": 100.0,
        "p10": 80.0, "p50": 100.0, "p90": 120.0,
    }
    # Keep one synthetic validation fold without coupling this service test to LightGBM.
    class Validation:
        folds = [type("Fold", (), {"predictions": [point]})()]

    monkeypatch.setattr(
        "app.modules.backtests.quantile_service.run_temporal_rolling_backtest",
        lambda *args, **kwargs: Validation(),
    )
    class Holdout:
        predictions = [point]
        holdout_from = selection.holdout_from
        holdout_to = selection.holdout_to

    monkeypatch.setattr(
        "app.modules.backtests.quantile_service.evaluate_temporal_holdout",
        lambda *args, **kwargs: Holdout(),
    )
    monkeypatch.setattr(
        "app.modules.backtests.quantile_service.fit_quantile_artifact",
        lambda *args, **kwargs: QuantileFitResult(
            QuantileLightGBMArtifact("p10", "p50", "p90", 30),
            {"training_rows": 10},
        ),
    )
    completed = quantiles.execute(queued.id)
    assert completed.status == ModelArtifactStatus.SUCCEEDED.value
    assert completed.metadata["validation_interval_metrics"]["coverage_p10_p90"] == 1.0
    assert ModelTrainingService(
        db_session, artifact_store=store
    ).latest_for_selection(selection.id).model_code == "M3"
    quantile_run = BacktestService(db_session).get_run(completed.source_run_id)
    assert quantile_run.model_code == "Q1"
    assert quantile_run.metrics is None
    before_activation = ForecastService(db_session, artifact_store=store).readiness(
        dataset_fingerprint=selection.dataset_fingerprint,
        target="revenue",
        horizon_days=30,
    )
    assert before_activation.ready is False
    assert before_activation.interval_candidate is not None
    assert "ACTIVE_INTERVAL_MODEL_REQUIRED" in before_activation.blockers
    assert quantiles.activate(completed.id, user).is_active is True
    ready = ForecastService(db_session, artifact_store=store).readiness(
        dataset_fingerprint=selection.dataset_fingerprint,
        target="revenue",
        horizon_days=30,
    )
    assert ready.ready is True
    assert ready.origin_date == completed.training_as_of

    class PointModel:
        def forecast(self, dataset, index, origin, dates):
            return ForecastOutput([100.0 for _ in dates])

    class IntervalModel:
        def forecast(self, dataset, index, origin, dates):
            return ForecastOutput(
                [100.0 for _ in dates],
                [{"p10": 80.0, "p50": 100.0, "p90": 120.0} for _ in dates],
            )

    store.load_point = lambda *args: PointModel()  # type: ignore[method-assign]
    store.load_quantile = lambda *args: IntervalModel()  # type: ignore[method-assign]
    request = ForecastCreateRequest(
        dataset_fingerprint=selection.dataset_fingerprint,
        horizon_days=30,
        origin_date=completed.training_as_of,
    )
    with pytest.raises(AppError) as queue_error:
        ForecastService(
            db_session, FullDispatcher(fail=True), store  # type: ignore[arg-type]
        ).enqueue(request, user)
    assert queue_error.value.code == "FORECAST_QUEUE_UNAVAILABLE"

    forecasts = ForecastService(db_session, dispatcher, store)  # type: ignore[arg-type]
    batch = forecasts.enqueue(request, user)
    duplicate = forecasts.enqueue(request, user)
    assert duplicate.id == batch.id
    result = forecasts.execute(batch.id)
    assert result.status == "succeeded"
    assert len(result.points) == 30
    assert result.points[0].p10 <= result.points[0].p50 <= result.points[0].p90
    assert [item.id for item in forecasts.list(
        dataset_fingerprint=selection.dataset_fingerprint,
        horizon_days=30,
        origin_date=result.origin_date,
        batch_status="succeeded",
        limit=20,
    )] == [result.id]
    assert forecasts.list(
        dataset_fingerprint=selection.dataset_fingerprint,
        horizon_days=30,
        origin_date=result.origin_date,
        batch_status="failed",
        limit=20,
    ) == []


def test_forecast_horizon_seven_requires_its_own_activation(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, selection, store = _point_artifact(db_session, monkeypatch)
    service = ForecastService(db_session, FullDispatcher(), store)
    with pytest.raises(AppError) as error:
        service.enqueue(
            ForecastCreateRequest(
                dataset_fingerprint=selection.dataset_fingerprint,
                horizon_days=7,
                origin_date=selection.selected_run.holdout_to + timedelta(days=1),
            ),
            user,
        )
    assert error.value.code == "ACTIVE_POINT_MODEL_REQUIRED"


def test_quantile_artifact_round_trip_and_checksum(tmp_path) -> None:
    store = ArtifactStore(tmp_path)
    artifact = QuantileLightGBMArtifact("model-10", "model-50", "model-90", 30)
    stored = store.write_quantile(
        artifact_id=2,
        selection_id=1,
        training_key="a" * 64,
        dataset_fingerprint="b" * 64,
        artifact=artifact,
        metadata={"horizon_days": 30},
    )
    assert store.load_quantile(stored.relative_path, stored.sha256) == artifact

    (tmp_path / stored.relative_path / "p50.txt").write_text("changed")
    with pytest.raises(ValueError, match="checksum"):
        store.verify(stored.relative_path, stored.sha256)


def test_quantile_lightgbm_produces_ordered_non_negative_intervals() -> None:
    start = date(2020, 1, 1)
    actuals = [
        SeriesPoint(start + timedelta(days=index), 100.0 + index % 14)
        for index in range(180)
    ]
    dataset = BacktestDataset(
        actuals=actuals,
        revenue_events=[
            RevenueEvent(point.date, point.date, point.value) for point in actuals
        ],
        maturity_days=0,
    )
    origin = actuals[160].date
    result = fit_quantile_artifact(
        dataset,
        training_as_of=origin,
        horizon_days=7,
        n_estimators=5,
        learning_rate=0.05,
        num_leaves=7,
        max_depth=3,
        min_child_samples=5,
        seed=42,
    )
    output = result.artifact.forecast(
        dataset,
        RevenueAsOfIndex(dataset.revenue_events),
        origin,
        [origin + timedelta(days=lead) for lead in range(1, 8)],
    )
    assert output.components is not None
    assert all(
        0 <= point["p10"] <= point["p50"] <= point["p90"]
        for point in output.components
    )
