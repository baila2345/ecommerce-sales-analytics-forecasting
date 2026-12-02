from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, ClassVar

from app.modules.backtests.datasets import RevenueAsOfIndex
from app.modules.backtests.features.direct_revenue import (
    DIRECT_FEATURE_NAMES,
    DIRECT_FEATURE_SCHEMA_HASH,
    build_forecast_matrix,
    build_training_matrix,
    revenue_scale_at_origin,
)
from app.modules.backtests.types import BacktestDataset, ForecastOutput


QUANTILES = (0.1, 0.5, 0.9)


@dataclass(frozen=True)
class QuantileLightGBMArtifact:
    p10_model: str
    p50_model: str
    p90_model: str
    horizon_days: int

    def forecast(
        self,
        dataset: BacktestDataset,
        index: RevenueAsOfIndex,
        origin_date: date,
        forecast_dates: list[date],
    ) -> ForecastOutput:
        from lightgbm import Booster
        from pandas import DataFrame

        rows = build_forecast_matrix(dataset, index, origin_date, forecast_dates)
        frame = DataFrame(rows, columns=list(DIRECT_FEATURE_NAMES))
        scale = revenue_scale_at_origin(dataset, index, origin_date)
        raw = [
            Booster(model_str=model).predict(frame)
            for model in (self.p10_model, self.p50_model, self.p90_model)
        ]
        ordered = [
            sorted(max(0.0, float(values[index_value]) * scale) for values in raw)
            for index_value in range(len(forecast_dates))
        ]
        return ForecastOutput(
            predictions=[values[1] for values in ordered],
            components=[
                {"p10": values[0], "p50": values[1], "p90": values[2]}
                for values in ordered
            ],
        )


@dataclass(frozen=True)
class QuantileLightGBMModel:
    n_estimators: int = 200
    learning_rate: float = 0.05
    num_leaves: int = 15
    max_depth: int = 5
    min_child_samples: int = 20
    seed: int = 42
    code: ClassVar[str] = "Q1"
    feature_schema_hash: ClassVar[str] = DIRECT_FEATURE_SCHEMA_HASH

    def forecast(
        self,
        dataset: BacktestDataset,
        index: RevenueAsOfIndex,
        origin_date: date,
        forecast_dates: list[date],
    ) -> ForecastOutput:
        horizon = max((value - origin_date).days for value in forecast_dates)
        artifact = fit_quantile_artifact(
            dataset,
            training_as_of=origin_date,
            horizon_days=horizon,
            n_estimators=self.n_estimators,
            learning_rate=self.learning_rate,
            num_leaves=self.num_leaves,
            max_depth=self.max_depth,
            min_child_samples=self.min_child_samples,
            seed=self.seed,
        ).artifact
        return artifact.forecast(dataset, index, origin_date, forecast_dates)


@dataclass(frozen=True)
class QuantileFitResult:
    artifact: QuantileLightGBMArtifact
    metadata: dict[str, Any]


def fit_quantile_artifact(
    dataset: BacktestDataset,
    *,
    training_as_of: date,
    horizon_days: int,
    n_estimators: int,
    learning_rate: float,
    num_leaves: int,
    max_depth: int,
    min_child_samples: int,
    seed: int,
) -> QuantileFitResult:
    from lightgbm import LGBMRegressor
    from pandas import DataFrame

    index = RevenueAsOfIndex(dataset.revenue_events)
    rows, targets = build_training_matrix(
        dataset, index, training_as_of, horizon_days
    )
    frame = DataFrame(rows, columns=list(DIRECT_FEATURE_NAMES))
    models: list[str] = []
    estimators: list[LGBMRegressor] = []
    for alpha in QUANTILES:
        estimator = LGBMRegressor(
            objective="quantile",
            alpha=alpha,
            n_estimators=n_estimators,
            learning_rate=learning_rate,
            num_leaves=num_leaves,
            max_depth=max_depth,
            min_child_samples=min_child_samples,
            random_state=seed,
            deterministic=True,
            force_col_wise=True,
            n_jobs=1,
            verbosity=-1,
        )
        estimator.fit(frame, targets)
        estimators.append(estimator)
        models.append(estimator.booster_.model_to_string())
    artifact = QuantileLightGBMArtifact(*models, horizon_days=horizon_days)
    dates = [
        training_as_of + timedelta(days=lead)
        for lead in range(1, horizon_days + 1)
    ]
    verification = artifact.forecast(dataset, index, training_as_of, dates)
    verification_frame = DataFrame(
        build_forecast_matrix(dataset, index, training_as_of, dates),
        columns=list(DIRECT_FEATURE_NAMES),
    )
    raw_quantiles = [estimator.predict(verification_frame) for estimator in estimators]
    crossing_count = int(sum(
        not (
            raw_quantiles[0][index_value]
            <= raw_quantiles[1][index_value]
            <= raw_quantiles[2][index_value]
        )
        for index_value in range(len(dates))
    ))
    return QuantileFitResult(
        artifact=artifact,
        metadata={
            "training_rows": len(rows),
            "quantiles": list(QUANTILES),
            "verification_prediction_count": len(verification.predictions),
            "crossing_policy": "pointwise_sort_v1",
            "verification_crossing_count_before_rearrangement": crossing_count,
        },
    )


def interval_metrics(predictions: list[dict[str, Any]]) -> dict[str, float]:
    if not predictions:
        raise ValueError("Interval metrics require predictions")
    pinball = {"p10": [], "p50": [], "p90": []}
    covered: list[bool] = []
    widths: list[float] = []
    for point in predictions:
        actual = float(point["actual"])
        for key, alpha in zip(pinball, QUANTILES, strict=True):
            error = actual - float(point[key])
            pinball[key].append(max(alpha * error, (alpha - 1) * error))
        covered.append(float(point["p10"]) <= actual <= float(point["p90"]))
        widths.append(float(point["p90"]) - float(point["p10"]))
    return {
        **{f"{key}_pinball": sum(values) / len(values) for key, values in pinball.items()},
        "coverage_p10_p90": sum(covered) / len(covered),
        "mean_interval_width": sum(widths) / len(widths),
    }
