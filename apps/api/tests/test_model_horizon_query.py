import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import create_access_token
from app.db.models import User, UserRole
from app.modules.backtests.quantile_service import QuantileTrainingService
from app.modules.backtests.selection_service import ModelSelectionService
from app.modules.backtests.training_service import ModelTrainingService


ROUTES = (
    ("/api/v1/models/selections/latest", ModelSelectionService, "latest"),
    ("/api/v1/models/active", ModelTrainingService, "active"),
    ("/api/v1/models/quantiles/active", QuantileTrainingService, "active"),
)


@pytest.mark.parametrize("path,service,method", ROUTES)
@pytest.mark.parametrize("horizon", (7, 30))
def test_model_horizon_query_accepts_valid_days(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    service: type,
    method: str,
    horizon: int,
) -> None:
    user = User(email="horizon@example.com", password_hash="hash", role=UserRole.ADMIN.value)
    db_session.add(user)
    db_session.commit()
    seen: list[int] = []

    def capture_horizon(_self: object, *args: object, **kwargs: object) -> None:
        seen.append(int(kwargs.get("horizon_days", args[-1] if args else -1)))
        raise AppError(status_code=404, code="TEST_LOOKUP", message="Parsed query reached service")

    monkeypatch.setattr(service, method, capture_horizon)
    response = client.get(
        path,
        params={"horizon_days": horizon, "dataset_fingerprint": "f" * 64},
        headers={"Authorization": f"Bearer {create_access_token(user.id, user.role)}"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TEST_LOOKUP"
    assert seen == [horizon]


@pytest.mark.parametrize("path,service,method", ROUTES)
@pytest.mark.parametrize("horizon", (8, "invalid"))
def test_model_horizon_query_rejects_other_values(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    service: type,
    method: str,
    horizon: int | str,
) -> None:
    user = User(email="horizon@example.com", password_hash="hash", role=UserRole.ADMIN.value)
    db_session.add(user)
    db_session.commit()
    called = False

    def unexpected_service_call(_self: object, *args: object, **kwargs: object) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(service, method, unexpected_service_call)
    response = client.get(
        path,
        params={"horizon_days": horizon, "dataset_fingerprint": "f" * 64},
        headers={"Authorization": f"Bearer {create_access_token(user.id, user.role)}"},
    )

    assert response.status_code == 422
    assert not called
