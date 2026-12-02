from app.core.database import SessionLocal
from app.modules.backtests.service import BacktestService


def execute_backtest_job(run_id: int) -> None:
    with SessionLocal() as session:
        BacktestService(session).execute_run(run_id)


def execute_holdout_job(selection_id: int) -> None:
    from app.modules.backtests.selection_service import ModelSelectionService

    with SessionLocal() as session:
        ModelSelectionService(session).execute_holdout(selection_id)


def execute_model_train_job(artifact_id: int) -> None:
    from app.modules.backtests.training_service import ModelTrainingService

    with SessionLocal() as session:
        ModelTrainingService(session).execute(artifact_id)


def execute_quantile_train_job(artifact_id: int) -> None:
    from app.modules.backtests.quantile_service import QuantileTrainingService

    with SessionLocal() as session:
        QuantileTrainingService(session).execute(artifact_id)


def execute_forecast_job(batch_id: int) -> None:
    from app.modules.forecasts.service import ForecastService

    with SessionLocal() as session:
        ForecastService(session).execute(batch_id)
