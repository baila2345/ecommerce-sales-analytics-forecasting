from dataclasses import dataclass
from datetime import date, timedelta
from math import isclose
from typing import Any

from app.modules.backtests.datasets import RevenueAsOfIndex
from app.modules.backtests.features.direct_decomposition import (
    AOV_FEATURE_NAMES,
    ORDERS_FEATURE_NAMES,
    build_decomposition_forecast_data,
    build_decomposition_training_data,
)
from app.modules.backtests.types import BacktestDataset, ForecastOutput


@dataclass(frozen=True)
class OrdersAovArtifact:
    orders_model: str
    aov_model: str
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

        features = build_decomposition_forecast_data(
            dataset,
            index,
            origin_date,
            forecast_dates,
        )
        orders_booster = Booster(model_str=self.orders_model)
        aov_booster = Booster(model_str=self.aov_model)
        orders = [
            max(0.0, float(value) * features.orders_scale)
            for value in orders_booster.predict(
                DataFrame(features.orders_rows, columns=list(ORDERS_FEATURE_NAMES))
            )
        ]
        aov = [
            max(0.0, float(value) * features.aov_scale)
            for value in aov_booster.predict(
                DataFrame(features.aov_rows, columns=list(AOV_FEATURE_NAMES))
            )
        ]
        return ForecastOutput(
            predictions=[
                predicted_orders * predicted_aov
                for predicted_orders, predicted_aov in zip(
                    orders,
                    aov,
                    strict=True,
                )
            ],
            components=[
                {
                    "predicted_orders": predicted_orders,
                    "predicted_aov": predicted_aov,
                }
                for predicted_orders, predicted_aov in zip(
                    orders,
                    aov,
                    strict=True,
                )
            ],
        )


@dataclass(frozen=True)
class OrdersAovFitResult:
    artifact: OrdersAovArtifact
    metadata: dict[str, Any]


def fit_orders_aov_artifact(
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
) -> OrdersAovFitResult:
    from lightgbm import LGBMRegressor
    from pandas import DataFrame

    index = RevenueAsOfIndex(dataset.revenue_events)
    training = build_decomposition_training_data(
        dataset,
        index,
        training_as_of,
        horizon_days,
    )

    def fit_estimator(
        rows: list[list[float]],
        targets: list[float],
        feature_names: tuple[str, ...],
        objective: str,
    ) -> LGBMRegressor:
        estimator = LGBMRegressor(
            objective=objective,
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
        estimator.fit(DataFrame(rows, columns=list(feature_names)), targets)
        return estimator

    orders_estimator = fit_estimator(
        training.orders_rows,
        training.orders_targets,
        ORDERS_FEATURE_NAMES,
        "poisson",
    )
    aov_estimator = fit_estimator(
        training.aov_rows,
        training.aov_targets,
        AOV_FEATURE_NAMES,
        "regression_l1",
    )
    artifact = OrdersAovArtifact(
        orders_model=orders_estimator.booster_.model_to_string(),
        aov_model=aov_estimator.booster_.model_to_string(),
        horizon_days=horizon_days,
    )

    forecast_dates = [
        training_as_of + timedelta(days=lead_day)
        for lead_day in range(1, horizon_days + 1)
    ]
    features = build_decomposition_forecast_data(
        dataset,
        index,
        training_as_of,
        forecast_dates,
    )
    original_orders = [
        max(0.0, float(value) * features.orders_scale)
        for value in orders_estimator.predict(
            DataFrame(features.orders_rows, columns=list(ORDERS_FEATURE_NAMES))
        )
    ]
    original_aov = [
        max(0.0, float(value) * features.aov_scale)
        for value in aov_estimator.predict(
            DataFrame(features.aov_rows, columns=list(AOV_FEATURE_NAMES))
        )
    ]
    original_predictions = [
        orders * aov
        for orders, aov in zip(original_orders, original_aov, strict=True)
    ]
    reloaded = artifact.forecast(
        dataset,
        index,
        training_as_of,
        forecast_dates,
    )
    max_abs_error = max(
        abs(original - loaded)
        for original, loaded in zip(
            original_predictions,
            reloaded.predictions,
            strict=True,
        )
    )
    if not all(
        isclose(original, loaded, rel_tol=1e-12, abs_tol=1e-9)
        for original, loaded in zip(
            original_predictions,
            reloaded.predictions,
            strict=True,
        )
    ):
        raise RuntimeError("Reloaded M3 artifact changed verification predictions")
    return OrdersAovFitResult(
        artifact=artifact,
        metadata={
            "orders_training_rows": len(training.orders_rows),
            "aov_training_rows": len(training.aov_rows),
            "verification_prediction_count": len(reloaded.predictions),
            "verification_max_abs_error": max_abs_error,
        },
    )
