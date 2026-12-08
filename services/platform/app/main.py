import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest
from prometheus_fastapi_instrumentator import Instrumentator
from sqlalchemy import create_engine, text

from app.api.v1.auth import router as auth_router
from app.api.v1.platform import router as platform_router
from app.core.config import settings
from app.core.errors import register_error_handlers
from app.core.metrics import DEPENDENCY_UP, refresh_platform_gauges
from app.core.storage import check_azurite_ready


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.db_engine = create_engine(settings.database_url, pool_pre_ping=True)
    app.state.check_azurite = check_azurite_ready
    yield
    app.state.db_engine.dispose()


def create_app(metrics_registry: CollectorRegistry | None = None) -> FastAPI:
    app = FastAPI(
        title="GridSense Platform API",
        version=settings.service_version,
        lifespan=lifespan,
    )
    register_error_handlers(app)

    inprogress_already_registered = "http_requests_in_progress" in getattr(
        REGISTRY, "_names_to_collectors", {}
    )
    if metrics_registry is None:
        metrics_registry = CollectorRegistry() if inprogress_already_registered else REGISTRY
    app.state.metrics_registry = metrics_registry

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = req_id
        response: Response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response

    Instrumentator(
        should_group_status_codes=False,
        should_ignore_untemplated=False,
        should_instrument_requests_inprogress=not inprogress_already_registered,
        excluded_handlers=["/metrics"],
        inprogress_name="http_requests_in_progress",
        inprogress_labels=True,
        registry=metrics_registry,
    ).instrument(app)

    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(platform_router, prefix="/api/v1")

    @app.get("/health")
    def health():
        return {"status": "alive"}

    @app.get("/ready")
    def ready(request: Request):
        failures: list[str] = []

        pg_ok = False
        try:
            with request.app.state.db_engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            pg_ok = True
        except Exception as exc:
            failures.append(f"postgres: {exc}")
        DEPENDENCY_UP.labels(dependency="postgres").set(1 if pg_ok else 0)

        az_checker = getattr(request.app.state, "check_azurite", check_azurite_ready)
        az_ok, az_msg = az_checker(settings.azurite_connection_string, timeout=2.0)
        if not az_ok:
            failures.append(f"azurite: {az_msg}")
        DEPENDENCY_UP.labels(dependency="azurite").set(1 if az_ok else 0)

        if failures:
            raise HTTPException(
                status_code=503,
                detail="Dependencies not ready: " + "; ".join(failures),
            )

        return {"status": "ready", "checks": {"postgres": "ok", "azurite": "ok"}}

    @app.get("/model-info")
    def model_info():
        return {
            "service": settings.service_name,
            "version": settings.service_version,
            "mlflow_tracking_uri": settings.mlflow_tracking_uri,
            "medallion_layers": ["bronze", "silver", "gold"],
        }

    @app.get("/metrics")
    def metrics(request: Request):
        az_checker = getattr(request.app.state, "check_azurite", check_azurite_ready)
        refresh_platform_gauges(
            request.app.state.db_engine,
            az_checker,
            settings.azurite_connection_string,
            settings.mlflow_tracking_uri,
        )
        return Response(
            content=generate_latest(request.app.state.metrics_registry),
            media_type=CONTENT_TYPE_LATEST,
        )

    return app


app = create_app()
