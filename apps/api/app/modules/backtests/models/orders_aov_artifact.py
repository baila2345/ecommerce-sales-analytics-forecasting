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

    def explain(
        self,
        dataset: BacktestDataset,
        index: RevenueAsOfIndex,
        origin_date: date,
        forecast_date: date,
        *,
        top_n: int = 8,
    ) -> dict[str, Any]:
        """Explain one M3 prediction without treating SHAP as causal."""
        from lightgbm import Booster
        from pandas import DataFrame

        if not 1 <= top_n <= 20:
            raise ValueError("top_n must be between 1 and 20")
        features = build_decomposition_forecast_data(
            dataset,
            index,
            origin_date,
            [forecast_date],
        )

        def component(
            model: str,
            row: list[float],
            feature_names: tuple[str, ...],
            scale: float,
            contribution_scale: str,
        ) -> dict[str, Any]:
            frame = DataFrame([row], columns=list(feature_names))
            booster = Booster(model_str=model)
            predicted_value = float(booster.predict(frame)[0]) * scale
            raw_prediction = float(booster.predict(frame, raw_score=True)[0])
            contributions = booster.predict(frame, pred_contrib=True)[0]
            native = [float(value) for value in contributions]
            ranked = sorted(
                zip(feature_names, row, native[:-1], strict=True),
                key=lambda item: abs(item[2]),
                reverse=True,
            )[:top_n]
            return {
                "predicted_value": max(0.0, predicted_value),
                "baseline_value": scale,
                "base_value": native[-1],
                "raw_prediction": raw_prediction,
                "contribution_scale": contribution_scale,
                "shap_additivity_error": abs(raw_prediction - sum(native)),
                "top_contributions": [
                    {
                        "feature_name": name,
                        "feature_value": float(value),
                        "contribution": contribution,
                    }
                    for name, value, contribution in ranked
                ],
            }

        orders = component(
            self.orders_model,
            features.orders_rows[0],
            ORDERS_FEATURE_NAMES,
            features.orders_scale,
            "raw_log_rate",
        )
        aov = component(
            self.aov_model,
            features.aov_rows[0],
            AOV_FEATURE_NAMES,
            features.aov_scale,
            "normalized_aov_score",
        )
        baseline_revenue = features.orders_scale * features.aov_scale
        predicted_revenue = (
            orders["predicted_value"] * aov["predicted_value"]
        )
        orders_contribution = (
            orders["predicted_value"] - features.orders_scale
        ) * features.aov_scale
        aov_contribution = orders["predicted_value"] * (
            aov["predicted_value"] - features.aov_scale
        )
        reconciled = (
            baseline_revenue + orders_contribution + aov_contribution
        )
        reference_to = origin_date - timedelta(days=dataset.maturity_days)
        return {
            "reference_from": reference_to - timedelta(days=27),
            "reference_to": reference_to,
            "reference_policy": "mature_component_mean_28_v1",
            "baseline_revenue": baseline_revenue,
            "predicted_revenue": predicted_revenue,
            "orders_contribution": orders_contribution,
            "aov_contribution": aov_contribution,
            "reconciliation_error": abs(predicted_revenue - reconciled),
            "orders": orders,
            "aov": aov,
        }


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
