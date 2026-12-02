from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class MonitoringAlertResponse(BaseModel):
    code: str
    severity: Literal["info", "warning"]
    message: str
    value: float | None = None
    threshold: float | None = None


class MonitoringResponse(BaseModel):
    point_model_run_id: int = Field(ge=1)
    dataset_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    horizon_days: Literal[7, 30]
    window_days: int = Field(ge=7, le=90)
    observed_from: date | None
    observed_to: date | None
    prediction_count: int = Field(ge=0)
    actual_count: int = Field(ge=0)
    actual_coverage: float = Field(ge=0, le=1)
    mae: float | None = Field(default=None, ge=0)
    rmse: float | None = Field(default=None, ge=0)
    wape: float | None = Field(default=None, ge=0)
    mean_bias: float | None = None
    interval_coverage_p10_p90: float | None = Field(default=None, ge=0, le=1)
    mean_interval_width: float | None = Field(default=None, ge=0)
    status: Literal["pending", "healthy", "warning"]
    alerts: list[MonitoringAlertResponse]
