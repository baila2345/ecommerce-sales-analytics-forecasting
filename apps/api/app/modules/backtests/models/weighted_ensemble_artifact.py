from dataclasses import dataclass
from datetime import date, timedelta
from math import isclose
from typing import Any

from app.modules.backtests.datasets import RevenueAsOfIndex
from app.modules.backtests.features.direct_revenue import (
    DIRECT_FEATURE_NAMES,
    build_forecast_matrix,
    build_training_matrix,
    revenue_scale_at_origin,
)
from app.modules.backtests.models.orders_aov_artifact import (
    OrdersAovArtifact,
    fit_orders_aov_artifact,
)
from app.modules.backtests.types import BacktestDataset, ForecastOutput


@dataclass(frozen=True)
class WeightedEnsembleArtifact:
    direct_model: str
    orders_model: str
    aov_model: str
    horizon_days: int
    alpha: float

    def forecast(
        self,
        dataset: BacktestDataset,
        index: RevenueAsOfIndex,
        origin_date: date,
        forecast_dates: list[date],
    ) -> ForecastOutput:
        from lightgbm import Booster
        from pandas import DataFrame

        direct_rows = build_forecast_matrix(
            dataset, index, origin_date, forecast_dates
        )
        scale = revenue_scale_at_origin(dataset, index, origin_date)
        direct = [
            max(0.0, float(value) * scale)
            for value in Booster(model_str=self.direct_model).predict(
                DataFrame(direct_rows, columns=list(DIRECT_FEATURE_NAMES))
            )
        ]
        decomposition = OrdersAovArtifact(
            orders_model=self.orders_model,
            aov_model=self.aov_model,
            horizon_days=self.horizon_days,
        ).forecast(dataset, index, origin_date, forecast_dates)
        predictions = [
            max(0.0, self.alpha * m2 + (1 - self.alpha) * m3)
            for m2, m3 in zip(
                direct, decomposition.predictions, strict=True
            )
        ]
        return ForecastOutput(
            predictions=predictions,
            components=[
                {
                    "predicted_m2": m2,
                    "predicted_m3": m3,
                    "ensemble_alpha": self.alpha,
                }
                for m2, m3 in zip(
                    direct, decomposition.predictions, strict=True
                )
            ],
        )


@dataclass(frozen=True)
class WeightedEnsembleFitResult:
    artifact: WeightedEnsembleArtifact
    metadata: dict[str, Any]


def fit_weighted_ensemble_artifact(
    dataset: BacktestDataset,
    *,
    training_as_of: date,
    horizon_days: int,
    alpha: float,
    m2_config: dict[str, int | float],
    m3_config: dict[str, int | float],
) -> WeightedEnsembleFitResult:
    from lightgbm import LGBMRegressor
    from pandas import DataFrame

    if not 0 <= alpha <= 1:
        raise ValueError("M4 selected alpha must be between 0 and 1")
    index = RevenueAsOfIndex(dataset.revenue_events)
    rows, targets = build_training_matrix(
        dataset, index, training_as_of, horizon_days
    )
    direct_estimator = LGBMRegressor(
        objective="regression_l1",
        n_estimators=int(m2_config["n_estimators"]),
        learning_rate=float(m2_config["learning_rate"]),
        num_leaves=int(m2_config["num_leaves"]),
        max_depth=int(m2_config["max_depth"]),
        min_child_samples=int(m2_config["min_child_samples"]),
        random_state=int(m2_config["seed"]),
        deterministic=True,
        force_col_wise=True,
        n_jobs=1,
        verbosity=-1,
    )
    direct_estimator.fit(
        DataFrame(rows, columns=list(DIRECT_FEATURE_NAMES)), targets
    )
    decomposition = fit_orders_aov_artifact(
        dataset,
        training_as_of=training_as_of,
        horizon_days=horizon_days,
        n_estimators=int(m3_config["n_estimators"]),
        learning_rate=float(m3_config["learning_rate"]),
        num_leaves=int(m3_config["num_leaves"]),
        max_depth=int(m3_config["max_depth"]),
        min_child_samples=int(m3_config["min_child_samples"]),
        seed=int(m3_config["seed"]),
    )
    artifact = WeightedEnsembleArtifact(
        direct_model=direct_estimator.booster_.model_to_string(),
        orders_model=decomposition.artifact.orders_model,
        aov_model=decomposition.artifact.aov_model,
        horizon_days=horizon_days,
        alpha=alpha,
    )
    dates = [
        training_as_of + timedelta(days=lead)
        for lead in range(1, horizon_days + 1)
    ]
    original_direct = [
        max(0.0, float(value) * revenue_scale_at_origin(
            dataset, index, training_as_of
        ))
        for value in direct_estimator.predict(
            DataFrame(
                build_forecast_matrix(dataset, index, training_as_of, dates),
                columns=list(DIRECT_FEATURE_NAMES),
            )
        )
    ]
    original_m3 = decomposition.artifact.forecast(
        dataset, index, training_as_of, dates
    ).predictions
    original = [
        max(0.0, alpha * m2 + (1 - alpha) * m3)
        for m2, m3 in zip(original_direct, original_m3, strict=True)
    ]
    reloaded = artifact.forecast(dataset, index, training_as_of, dates)
    if not all(
        isclose(expected, actual, rel_tol=1e-12, abs_tol=1e-9)
        for expected, actual in zip(
            original, reloaded.predictions, strict=True
        )
    ):
        raise RuntimeError("Reloaded M4 artifact changed verification predictions")
    return WeightedEnsembleFitResult(
        artifact=artifact,
        metadata={
            "direct_training_rows": len(rows),
            **decomposition.metadata,
            "verification_prediction_count": len(reloaded.predictions),
            "verification_max_abs_error": max(
                abs(expected - actual)
                for expected, actual in zip(
                    original, reloaded.predictions, strict=True
                )
            ),
        },
    )
