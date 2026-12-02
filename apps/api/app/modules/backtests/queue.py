from typing import Protocol

from redis import Redis
from rq import Queue
from rq.serializers import JSONSerializer

from app.core.config import get_settings


BACKTEST_QUEUE = "model-backtests"


class BacktestDispatcher(Protocol):
    def enqueue(self, run_id: int) -> str: ...

    def enqueue_holdout(self, selection_id: int) -> str: ...

    def enqueue_train(self, artifact_id: int) -> str: ...

    def enqueue_quantile(self, artifact_id: int) -> str: ...

    def enqueue_forecast(self, batch_id: int) -> str: ...


class RQBacktestDispatcher:
    def __init__(self) -> None:
        connection = Redis.from_url(get_settings().redis_url)
        self.queue = Queue(
            BACKTEST_QUEUE,
            connection=connection,
            serializer=JSONSerializer,
        )

    def enqueue(self, run_id: int) -> str:
        from app.modules.backtests.jobs import execute_backtest_job

        job = self.queue.enqueue(
            execute_backtest_job,
            run_id,
            job_timeout=3600,
            result_ttl=86400,
            failure_ttl=604800,
        )
        return job.id

    def enqueue_holdout(self, selection_id: int) -> str:
        from app.modules.backtests.jobs import execute_holdout_job

        job = self.queue.enqueue(
            execute_holdout_job,
            selection_id,
            job_timeout=3600,
            result_ttl=86400,
            failure_ttl=604800,
        )
        return job.id

    def enqueue_train(self, artifact_id: int) -> str:
        from app.modules.backtests.jobs import execute_model_train_job

        job = self.queue.enqueue(
            execute_model_train_job,
            artifact_id,
            job_timeout=3600,
            result_ttl=86400,
            failure_ttl=604800,
        )
        return job.id

    def enqueue_quantile(self, artifact_id: int) -> str:
        from app.modules.backtests.jobs import execute_quantile_train_job

        job = self.queue.enqueue(
            execute_quantile_train_job, artifact_id, job_timeout=3600,
            result_ttl=86400, failure_ttl=604800,
        )
        return job.id

    def enqueue_forecast(self, batch_id: int) -> str:
        from app.modules.backtests.jobs import execute_forecast_job

        job = self.queue.enqueue(
            execute_forecast_job, batch_id, job_timeout=600,
            result_ttl=86400, failure_ttl=604800,
        )
        return job.id


def get_backtest_dispatcher() -> BacktestDispatcher:
    return RQBacktestDispatcher()
