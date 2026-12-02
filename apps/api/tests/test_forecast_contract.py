from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import utc_now
from app.core.security import create_access_token
from app.db.models import (
    ForecastBatch,
    ForecastBatchStatus,
    ForecastPoint,
    ModelArtifact,
    ModelArtifactStatus,
)
from app.modules.backtests.schemas import ModelSelectionRequest
from app.modules.backtests.selection_service import ModelSelectionService
from app.modules.forecasts.identity import forecast_batch_key
from app.modules.forecasts.schemas import (
    ForecastBatchResponse,
    ForecastCreateRequest,
    ForecastPointResponse,
)
from test_model_selection import seed_candidates


def seed_forecast_lineage(db_session: Session):
    user, runs = seed_candidates(db_session)
    selection = ModelSelectionService(db_session).select(
        ModelSelectionRequest(run_ids=[run.id for run in runs]), user
    )
    point_run = runs[3]
    interval_run = runs[2]
    common = {
        "selection_id": selection.id,
        "snapshot_id": point_run.snapshot_id,
        "dataset_fingerprint": point_run.dataset_fingerprint,
        "target": "revenue",
        "horizon_days": 30,
        "status": ModelArtifactStatus.SUCCEEDED.value,
        "fit_policy_version": "test-fit-v1",
        "training_as_of": date(2021, 11, 1),
        "label_cutoff": date(2021, 10, 2),
        "created_by_id": user.id,
        "completed_at": utc_now(),
    }
    point_artifact = ModelArtifact(
        **common,
        training_key="1" * 64,
        source_run_id=point_run.id,
        model_code="M3",
        artifact_path="point/artifact",
        artifact_sha256="a" * 64,
    )
    interval_artifact = ModelArtifact(
        **common,
        training_key="2" * 64,
        source_run_id=interval_run.id,
        model_code="M2",
        artifact_path="interval/artifact",
        artifact_sha256="b" * 64,
    )
    db_session.add_all([point_artifact, interval_artifact])
    db_session.commit()
    return user, point_run, point_artifact, interval_run, interval_artifact


def build_batch(db_session: Session) -> ForecastBatch:
    user, point_run, point_artifact, interval_run, interval_artifact = (
        seed_forecast_lineage(db_session)
    )
    origin = date(2021, 10, 2)
    feature_cutoff = origin - timedelta(days=30)
    policy = "point-interval-v1"
    key = forecast_batch_key(
        dataset_fingerprint=point_run.dataset_fingerprint,
        target="revenue",
        horizon_days=30,
        origin_date=origin,
        feature_cutoff_date=feature_cutoff,
        point_model_run_id=point_run.id,
        point_artifact_id=point_artifact.id,
        interval_model_run_id=interval_run.id,
        interval_artifact_id=interval_artifact.id,
        forecast_policy_version=policy,
    )
    return ForecastBatch(
        batch_key=key,
        snapshot_id=point_run.snapshot_id,
        dataset_fingerprint=point_run.dataset_fingerprint,
        target="revenue",
        horizon_days=30,
        origin_date=origin,
        feature_cutoff_date=feature_cutoff,
        point_model_run_id=point_run.id,
        point_artifact_id=point_artifact.id,
        interval_model_run_id=interval_run.id,
        interval_artifact_id=interval_artifact.id,
        forecast_policy_version=policy,
        status=ForecastBatchStatus.SUCCEEDED.value,
        created_by_id=user.id,
        started_at=utc_now(),
        generated_at=utc_now(),
        completed_at=utc_now(),
    )


def test_forecast_request_contract_bounds_horizon_and_fingerprint() -> None:
    request = ForecastCreateRequest(
        dataset_fingerprint="a" * 64,
        horizon_days=7,
        origin_date=date(2021, 10, 2),
    )
    assert request.target == "revenue"

    with pytest.raises(ValidationError):
        ForecastCreateRequest(
            dataset_fingerprint="not-a-fingerprint",
            horizon_days=30,
            origin_date=date(2021, 10, 2),
        )

    with pytest.raises(ValidationError):
        ForecastCreateRequest(
            dataset_fingerprint="a" * 64,
            horizon_days=14,
            origin_date=date(2021, 10, 2),
        )


def test_forecast_readiness_api_reports_missing_horizon_lineage(
    client: TestClient, db_session: Session
) -> None:
    user, runs = seed_candidates(db_session)
    token = create_access_token(user.id, user.role)
    response = client.get(
        "/api/v1/forecasts/readiness",
        params={
            "dataset_fingerprint": runs[0].dataset_fingerprint,
            "horizon_days": 7,
        },
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ready"] is False
    assert payload["point_artifact"] is None
    assert "ACTIVE_POINT_MODEL_REQUIRED" in payload["blockers"]

    invalid = client.get(
        "/api/v1/forecasts/readiness",
        params={
            "dataset_fingerprint": runs[0].dataset_fingerprint,
            "horizon_days": 14,
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert invalid.status_code == 422


def test_forecast_batch_key_covers_model_lineage() -> None:
    values = {
        "dataset_fingerprint": "a" * 64,
        "target": "revenue",
        "horizon_days": 30,
        "origin_date": date(2021, 10, 2),
        "feature_cutoff_date": date(2021, 9, 2),
        "point_model_run_id": 1,
        "point_artifact_id": 2,
        "interval_model_run_id": 3,
        "interval_artifact_id": 4,
        "forecast_policy_version": "point-interval-v1",
    }
    first = forecast_batch_key(**values)
    duplicate = forecast_batch_key(**values)
    changed = forecast_batch_key(**{**values, "interval_artifact_id": 5})

    assert first == duplicate
    assert len(first) == 64
    assert changed != first


def test_forecast_batch_persists_lineage_and_ordered_points(
    db_session: Session,
) -> None:
    batch = build_batch(db_session)
    batch.points = [
        ForecastPoint(
            forecast_date=batch.origin_date + timedelta(days=1),
            actual_value=None,
            point_value=Decimal("100.25"),
            p10=Decimal("80.00"),
            p50=Decimal("98.00"),
            p90=Decimal("125.00"),
        )
    ]
    db_session.add(batch)
    db_session.commit()
    db_session.refresh(batch)

    response = ForecastBatchResponse.model_validate(batch)
    assert response.point_model_run_id == batch.point_model_run_id
    assert response.interval_artifact_id == batch.interval_artifact_id
    assert response.points[0].p10 == 80.0
    assert response.points[0].actual_value is None

    duplicate = ForecastBatch(
        batch_key=batch.batch_key,
        snapshot_id=batch.snapshot_id,
        dataset_fingerprint=batch.dataset_fingerprint,
        target=batch.target,
        horizon_days=batch.horizon_days,
        origin_date=batch.origin_date,
        feature_cutoff_date=batch.feature_cutoff_date,
        point_model_run_id=batch.point_model_run_id,
        point_artifact_id=batch.point_artifact_id,
        interval_model_run_id=batch.interval_model_run_id,
        interval_artifact_id=batch.interval_artifact_id,
        forecast_policy_version=batch.forecast_policy_version,
        status=ForecastBatchStatus.QUEUED.value,
    )
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_forecast_points_reject_crossed_quantiles(db_session: Session) -> None:
    batch = build_batch(db_session)
    batch.points = [
        ForecastPoint(
            forecast_date=batch.origin_date + timedelta(days=1),
            actual_value=None,
            point_value=Decimal("100"),
            p10=Decimal("120"),
            p50=Decimal("100"),
            p90=Decimal("130"),
        )
    ]
    db_session.add(batch)

    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    with pytest.raises(ValidationError):
        ForecastPointResponse(
            forecast_date=date(2021, 10, 3),
            actual_value=None,
            point_value=100,
            p10=120,
            p50=100,
            p90=130,
        )
