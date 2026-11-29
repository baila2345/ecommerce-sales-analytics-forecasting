from app.core.database import SessionLocal
from app.modules.backtests.service import BacktestService


def execute_backtest_job(run_id: int) -> None:
    with SessionLocal() as session:
        BacktestService(session).execute_run(run_id)


def execute_holdout_job(selection_id: int) -> None:
    from app.modules.backtests.selection_service import ModelSelectionService

    with SessionLocal() as session:
        ModelSelectionService(session).execute_holdout(selection_id)
