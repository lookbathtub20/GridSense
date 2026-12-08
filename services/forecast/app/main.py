from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1 import forecast as forecast_api
from app.api.v1 import health as health_api
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.log import setup_logging
from app.core.observability import MODEL_INFO, RequestContextMiddleware
from app.ml.bundle import ModelBundle, resolve_and_load
from app.ml.calendar_features import load_holidays
from app.repositories.data_repo import DataRepo
from app.services.forecast_service import ForecastService


def create_app(settings: Settings | None = None, repo=None, bundle: ModelBundle | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not settings.jwt_secret:
            raise RuntimeError("JWT_SECRET is not set")      # fail early, not on the first request
        b = bundle or resolve_and_load(settings)               # model loaded once, not per request
        r = repo or DataRepo(settings.database_url)
        app.state.bundle, app.state.repo = b, r
        app.state.service = ForecastService(r, b, load_holidays(settings.holidays_csv),
                                            settings.max_history_gap_hours)
        MODEL_INFO.labels(model_version=b.version).set(1)
        yield
        app.state.service = None

    app = FastAPI(title="GridSense Forecast API", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(health_api.router)
    app.include_router(forecast_api.router, prefix="/api/v1")
    return app


app = create_app()
