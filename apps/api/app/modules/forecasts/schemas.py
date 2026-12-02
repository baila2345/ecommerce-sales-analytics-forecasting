from datetime import date, datetime
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator


ForecastStatus = Literal["queued", "running", "succeeded", "failed"]


class ForecastCreateRequest(BaseModel):
    """Request a forecast; the server resolves both active model artifacts."""

    dataset_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    target: Literal["revenue"] = "revenue"
    horizon_days: Literal[7, 30] = 30
    origin_date: date


class ForecastPointResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    forecast_date: date
    actual_value: float | None = Field(default=None, ge=0)
    actual_snapshot_id: int | None = Field(default=None, ge=1)
    actual_reconciled_at: datetime | None = None
    point_value: float = Field(ge=0)
    p10: float = Field(ge=0)
    p50: float = Field(ge=0)
    p90: float = Field(ge=0)

    @model_validator(mode="after")
    def validate_quantile_order(self) -> "ForecastPointResponse":
        if not self.p10 <= self.p50 <= self.p90:
            raise ValueError("Forecast quantiles must satisfy p10 <= p50 <= p90")
        return self


class ForecastBatchResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(ge=1)
    status: ForecastStatus
    batch_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    snapshot_id: int = Field(ge=1)
    dataset_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    target: Literal["revenue"]
    horizon_days: Literal[7, 30]
    origin_date: date
    feature_cutoff_date: date
    point_model_run_id: int = Field(ge=1)
    point_artifact_id: int = Field(ge=1)
    interval_model_run_id: int = Field(ge=1)
    interval_artifact_id: int = Field(ge=1)
    forecast_policy_version: str
    points: list[ForecastPointResponse] = Field(default_factory=list)
    job_id: str | None
    error: dict[str, Any] | None = Field(
        default=None,
        validation_alias=AliasChoices("error", "error_json"),
    )
    created_at: datetime
    started_at: datetime | None
    generated_at: datetime | None
    completed_at: datetime | None


class ForecastArtifactReadiness(BaseModel):
    id: int = Field(ge=1)
    status: ForecastStatus
    selection_id: int = Field(ge=1)
    source_run_id: int = Field(ge=1)
    model_code: str
    is_active: bool
    training_as_of: date
    label_cutoff: date
    error: dict[str, Any] | None = None


class ForecastReadinessResponse(BaseModel):
    dataset_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    target: Literal["revenue"]
    horizon_days: Literal[7, 30]
    ready: bool
    origin_date: date | None
    feature_cutoff_date: date | None
    point_artifact: ForecastArtifactReadiness | None
    interval_artifact: ForecastArtifactReadiness | None
    interval_candidate: ForecastArtifactReadiness | None
    blockers: list[str]


class ShapContributionResponse(BaseModel):
    feature_name: str
    feature_value: float
    contribution: float


class ComponentExplanationResponse(BaseModel):
    predicted_value: float = Field(ge=0)
    baseline_value: float = Field(ge=0)
    base_value: float
    raw_prediction: float
    contribution_scale: str
    shap_additivity_error: float = Field(ge=0)
    top_contributions: list[ShapContributionResponse]


class ForecastDecompositionResponse(BaseModel):
    reference_from: date
    reference_to: date
    reference_policy: str
    baseline_revenue: float = Field(ge=0)
    predicted_revenue: float = Field(ge=0)
    orders_contribution: float
    aov_contribution: float
    reconciliation_error: float = Field(ge=0)
    orders: ComponentExplanationResponse
    aov: ComponentExplanationResponse


class ForecastExplanationResponse(BaseModel):
    batch_id: int = Field(ge=1)
    forecast_date: date
    point_model_run_id: int = Field(ge=1)
    point_artifact_id: int = Field(ge=1)
    model_code: str
    supported: bool
    message: str | None = None
    decomposition: ForecastDecompositionResponse | None = None
