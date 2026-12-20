from datetime import date
from enum import IntEnum
from typing import Literal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.db.models import User, UserRole
from app.modules.auth.dependencies import require_roles
from app.modules.backtests.queue import BacktestDispatcher, get_backtest_dispatcher
from app.modules.forecasts.schemas import (
    ForecastBatchResponse,
    ForecastCreateRequest,
    ForecastExplanationResponse,
    ForecastReadinessResponse,
)
from app.modules.forecasts.service import ForecastService
from app.modules.forecasts.explanation_service import ForecastExplanationService


router = APIRouter(prefix="/forecasts", tags=["forecasts"])
forecast_writer = require_roles(UserRole.ADMIN, UserRole.ANALYST)
forecast_reader = require_roles(UserRole.ADMIN, UserRole.ANALYST, UserRole.MANAGER)
forecast_admin = require_roles(UserRole.ADMIN)


class ForecastHorizon(IntEnum):
    DAYS_7 = 7
    DAYS_30 = 30


@router.post("", response_model=ForecastBatchResponse, status_code=status.HTTP_202_ACCEPTED)
def create_forecast(
    request: ForecastCreateRequest,
    session: Session = Depends(get_db),
    dispatcher: BacktestDispatcher = Depends(get_backtest_dispatcher),
    user: User = Depends(forecast_writer),
) -> ForecastBatchResponse:
    return ForecastService(session, dispatcher).enqueue(request, user)


@router.get("", response_model=list[ForecastBatchResponse])
def list_forecasts(
    dataset_fingerprint: str | None = Query(
        default=None, pattern=r"^[0-9a-f]{64}$"
    ),
    horizon_days: ForecastHorizon | None = None,
    origin_date: date | None = None,
    batch_status: Literal["queued", "running", "succeeded", "failed"] | None = Query(
        default=None, alias="status"
    ),
    limit: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(get_db),
    _user: User = Depends(forecast_reader),
) -> list[ForecastBatchResponse]:
    return ForecastService(session).list(
        dataset_fingerprint=dataset_fingerprint,
        horizon_days=int(horizon_days) if horizon_days is not None else None,
        origin_date=origin_date,
        batch_status=batch_status,
        limit=limit,
    )


@router.get("/readiness", response_model=ForecastReadinessResponse)
def get_forecast_readiness(
    dataset_fingerprint: str = Query(pattern=r"^[0-9a-f]{64}$"),
    target: Literal["revenue"] = "revenue",
    horizon_days: ForecastHorizon = ForecastHorizon.DAYS_30,
    session: Session = Depends(get_db),
    _user: User = Depends(forecast_reader),
) -> ForecastReadinessResponse:
    return ForecastService(session).readiness(
        dataset_fingerprint=dataset_fingerprint,
        target=target,
        horizon_days=int(horizon_days),
    )


@router.get("/{batch_id}", response_model=ForecastBatchResponse)
def get_forecast(
    batch_id: int, session: Session = Depends(get_db),
    _user: User = Depends(forecast_reader),
) -> ForecastBatchResponse:
    return ForecastService(session).get(batch_id)


@router.delete("/{batch_id}", response_model=dict[str, int])
def delete_forecast(
    batch_id: int,
    session: Session = Depends(get_db),
    user: User = Depends(forecast_admin),
) -> dict[str, int]:
    return ForecastService(session).delete(batch_id, user)


@router.get(
    "/{batch_id}/explanations", response_model=ForecastExplanationResponse
)
def explain_forecast(
    batch_id: int,
    forecast_date: date,
    top_n: int = Query(default=8, ge=1, le=12),
    session: Session = Depends(get_db),
    _user: User = Depends(forecast_reader),
) -> ForecastExplanationResponse:
    return ForecastExplanationService(session).explain(
        batch_id, forecast_date, top_n=top_n
    )
