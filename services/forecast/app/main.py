from contextlib import asynccontextmanager

from fastapi import FastAPI
from prometheus_client import REGISTRY, CollectorRegistry
from prometheus_fastapi_instrumentator import Instrumentator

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


def create_app(
    settings: Settings | None = None,
    repo=None,
    bundle: ModelBundle | None = None,
    metrics_registry: CollectorRegistry | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not settings.jwt_secret:
            raise RuntimeError("JWT_SECRET is not set")
        b = bundle or resolve_and_load(settings)
        r = repo or DataRepo(settings.database_url)
        app.state.bundle, app.state.repo = b, r
        app.state.service = ForecastService(
            r,
            b,
            load_holidays(settings.holidays_csv),
            settings.max_history_gap_hours,
        )
        MODEL_INFO.labels(model_version=b.version).set(1)
        yield
        app.state.service = None

    app = FastAPI(title="GridSense Forecast API", version=settings.service_version, lifespan=lifespan)
    app.state.settings = settings

    inprogress_registered = "http_requests_in_progress" in getattr(
        REGISTRY, "_names_to_collectors", {}
    )
    if metrics_registry is None:
        metrics_registry = CollectorRegistry() if inprogress_registered else REGISTRY
    app.state.metrics_registry = metrics_registry

    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)

    Instrumentator(
        should_group_status_codes=False,
        should_ignore_untemplated=False,
        should_instrument_requests_inprogress=not inprogress_registered,
        excluded_handlers=["/metrics"],
        inprogress_name="http_requests_in_progress",
        inprogress_labels=True,
        registry=metrics_registry,
    ).instrument(app)

    app.include_router(health_api.router)
    app.include_router(forecast_api.router, prefix="/api/v1")
    return app


app = create_app()
