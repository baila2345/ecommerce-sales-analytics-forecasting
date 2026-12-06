from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.middleware import RequestIdMiddleware
from app.modules.analytics.router import router as analytics_router
from app.modules.auth.router import router as auth_router
from app.modules.backtests.router import router as backtests_router
from app.modules.customers.router import router as customers_router
from app.modules.data_quality.router import router as data_quality_router
from app.modules.datasets.router import router as datasets_router
from app.modules.forecasts.router import router as forecasts_router
from app.modules.imports.router import router as imports_router
from app.modules.monitoring.router import router as monitoring_router


settings = get_settings()


def create_app() -> FastAPI:
    application = FastAPI(
        title="E-commerce Sales Analytics API",
        version="0.1.0",
    )

    application.add_middleware(RequestIdMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_error_handlers(application)
    application.include_router(auth_router, prefix="/api/v1")
    application.include_router(imports_router, prefix="/api/v1")
    application.include_router(analytics_router, prefix="/api/v1")
    application.include_router(data_quality_router, prefix="/api/v1")
    application.include_router(datasets_router, prefix="/api/v1")
    application.include_router(backtests_router, prefix="/api/v1")
    application.include_router(customers_router, prefix="/api/v1")
    application.include_router(forecasts_router, prefix="/api/v1")
    application.include_router(monitoring_router, prefix="/api/v1")

    @application.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "api"}

    return application


app = create_app()
