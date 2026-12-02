from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.core.errors import AppError
from app.db.models import DailySale, ForecastPoint, User, UserRole
from app.modules.backtests.types import BacktestDataset
from app.modules.forecasts.explanation_service import ForecastExplanationService
from app.modules.forecasts.service import ForecastService
from app.modules.monitoring.service import MonitoringService
from test_forecast_contract import build_batch


def add_forecast_points(db_session: Session, *, mature_count: int) -> tuple:
    batch = build_batch(db_session)
    batch.points = [
        ForecastPoint(
            forecast_date=batch.origin_date + timedelta(days=lead),
            point_value=Decimal("100"),
            p10=Decimal("80"),
            p50=Decimal("98"),
            p90=Decimal("120"),
        )
        for lead in range(1, 31)
    ]
    db_session.add(batch)
    db_session.flush()
    for lead in range(1, mature_count + 1):
        db_session.add(
            DailySale(
                snapshot_id=batch.snapshot_id,
                sales_date=batch.origin_date + timedelta(days=lead),
                sales_value=Decimal("100"),
                orders_count=2,
                customer_count=2,
                items_count=2,
                aov=Decimal("50"),
                is_mature=True,
            )
        )
    db_session.commit()
    return batch, batch.snapshot


def test_actual_reconciliation_only_fills_mature_values_once(
    db_session: Session,
) -> None:
    batch, snapshot = add_forecast_points(db_session, mature_count=2)
    response = ForecastService(db_session).get(batch.id)

    assert response.points[0].actual_value == 100
    assert response.points[0].actual_snapshot_id == snapshot.id
    assert response.points[0].actual_reconciled_at is not None
    assert response.points[1].actual_value == 100
    assert response.points[2].actual_value is None

    sale = db_session.get(
        DailySale,
        (snapshot.id, batch.origin_date + timedelta(days=1)),
    )
    assert sale is not None
    sale.sales_value = Decimal("999")
    db_session.commit()
    unchanged = ForecastService(db_session).get(batch.id)
    assert unchanged.points[0].actual_value == 100


def test_monitoring_reports_metrics_and_interval_coverage(
    db_session: Session,
) -> None:
    batch, _snapshot = add_forecast_points(db_session, mature_count=5)
    report = MonitoringService(db_session).get(
        batch.point_model_run_id, window_days=30
    )

    assert report.status == "healthy"
    assert report.actual_count == 5
    assert report.prediction_count == 5
    assert report.actual_coverage == 1
    assert report.mae == 0
    assert report.wape == 0
    assert report.interval_coverage_p10_p90 == 1
    assert report.mean_interval_width == 40
    assert report.alerts == []


def test_monitoring_waits_for_enough_mature_actuals(db_session: Session) -> None:
    batch, _snapshot = add_forecast_points(db_session, mature_count=2)
    report = MonitoringService(db_session).get(
        batch.point_model_run_id, window_days=30
    )

    assert report.status == "pending"
    assert report.mae is None
    assert [alert.code for alert in report.alerts] == ["INSUFFICIENT_ACTUALS"]


class ExplainableModel:
    def explain(self, *_args, **_kwargs):
        component = {
            "predicted_value": 10.0,
            "baseline_value": 9.0,
            "base_value": 8.0,
            "raw_prediction": 10.0,
            "contribution_scale": "test_score",
            "shap_additivity_error": 0.0,
            "top_contributions": [
                {
                    "feature_name": "lead_day",
                    "feature_value": 1.0,
                    "contribution": 2.0,
                }
            ],
        }
        return {
            "reference_from": _args[2] - timedelta(days=57),
            "reference_to": _args[2] - timedelta(days=30),
            "reference_policy": "mature_component_mean_28_v1",
            "baseline_revenue": 81.0,
            "predicted_revenue": 100.0,
            "orders_contribution": 9.0,
            "aov_contribution": 10.0,
            "reconciliation_error": 0.0,
            "orders": component,
            "aov": component,
        }


class ExplainStore:
    def load_m3(self, *_args):
        return ExplainableModel()


def test_m3_explanation_is_bound_to_persisted_forecast(
    db_session: Session,
) -> None:
    batch, _snapshot = add_forecast_points(db_session, mature_count=0)
    service = ForecastExplanationService(db_session, ExplainStore())  # type: ignore[arg-type]
    service.backtests.backtest_dataset = lambda _snapshot_id: BacktestDataset(  # type: ignore[method-assign]
        actuals=[], revenue_events=[], maturity_days=30
    )

    result = service.explain(
        batch.id, batch.points[0].forecast_date, top_n=8
    )
    assert result.supported is True
    assert result.decomposition is not None
    assert result.decomposition.predicted_revenue == 100
    assert result.decomposition.reconciliation_error == 0

    batch.points[0].point_value = Decimal("200")
    db_session.commit()
    with pytest.raises(AppError) as error:
        service.explain(batch.id, batch.points[0].forecast_date, top_n=8)
    assert error.value.code == "EXPLANATION_LINEAGE_MISMATCH"


def test_explanation_rejects_date_outside_batch(db_session: Session) -> None:
    batch, _snapshot = add_forecast_points(db_session, mature_count=0)
    with pytest.raises(AppError) as error:
        ForecastExplanationService(
            db_session, ExplainStore()  # type: ignore[arg-type]
        ).explain(
            batch.id, batch.origin_date, top_n=8
        )
    assert error.value.code == "FORECAST_POINT_NOT_FOUND"


def test_manager_can_read_monitoring_api(
    client: TestClient, db_session: Session
) -> None:
    batch, _snapshot = add_forecast_points(db_session, mature_count=5)
    manager = User(
        email="monitoring-manager@example.com",
        password_hash="hash",
        role=UserRole.MANAGER.value,
    )
    db_session.add(manager)
    db_session.commit()
    token = create_access_token(manager.id, manager.role)

    response = client.get(
        "/api/v1/monitoring",
        params={"run_id": batch.point_model_run_id, "window_days": 30},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "healthy"


def test_explanation_api_validates_limit_and_returns_contract(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batch, _snapshot = add_forecast_points(db_session, mature_count=0)
    user = batch.created_by
    token = create_access_token(user.id, user.role)
    payload = {
        "batch_id": batch.id,
        "forecast_date": batch.points[0].forecast_date,
        "point_model_run_id": batch.point_model_run_id,
        "point_artifact_id": batch.point_artifact_id,
        "model_code": "M3",
        "supported": False,
        "message": "test",
        "decomposition": None,
    }
    monkeypatch.setattr(
        ForecastExplanationService,
        "explain",
        lambda *_args, **_kwargs: payload,
    )
    headers = {"Authorization": f"Bearer {token}"}

    response = client.get(
        f"/api/v1/forecasts/{batch.id}/explanations",
        params={"forecast_date": batch.points[0].forecast_date, "top_n": 8},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["model_code"] == "M3"

    invalid = client.get(
        f"/api/v1/forecasts/{batch.id}/explanations",
        params={"forecast_date": batch.points[0].forecast_date, "top_n": 99},
        headers=headers,
    )
    assert invalid.status_code == 422
