import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest
from prometheus_fastapi_instrumentator import Instrumentator
from sqlalchemy import create_engine, text

from app.api.v1.anomalies import router as anomaly_router
from app.core.config import settings
from app.core.errors import register_error_handlers
from app.core.metrics import DEPENDENCY_UP, load_model_metadata, refresh_anomaly_gauges


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.db_engine = create_engine(settings.database_url, pool_pre_ping=True)
    yield
    app.state.db_engine.dispose()


def create_app(metrics_registry: CollectorRegistry | None = None) -> FastAPI:
    app = FastAPI(
        title="GridSense Anomaly API",
        version=settings.service_version,
        lifespan=lifespan,
    )
    register_error_handlers(app)

    inprogress_registered = "http_requests_in_progress" in getattr(
        REGISTRY, "_names_to_collectors", {}
    )
    if metrics_registry is None:
        metrics_registry = CollectorRegistry() if inprogress_registered else REGISTRY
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
        should_instrument_requests_inprogress=not inprogress_registered,
        excluded_handlers=["/metrics"],
        inprogress_name="http_requests_in_progress",
        inprogress_labels=True,
        registry=metrics_registry,
    ).instrument(app)

    app.include_router(anomaly_router, prefix="/api/v1")

    @app.get("/health")
    def health():
        return {"status": "alive"}

    @app.get("/ready")
    def ready(request: Request):
        try:
            with request.app.state.db_engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            DEPENDENCY_UP.labels(dependency="postgres").set(1)
            return {"status": "ready", "checks": {"postgres": "ok"}}
        except Exception as exc:
            DEPENDENCY_UP.labels(dependency="postgres").set(0)
            raise HTTPException(status_code=503, detail=f"Database not ready: {exc}")

    @app.get("/model-info")
    def model_info(request: Request):
        meta = load_model_metadata()
        latest_run = None
        try:
            with request.app.state.db_engine.connect() as conn:
                row = conn.execute(
                    text("SELECT run_id, model_version, scored_at FROM public.anomaly_scores ORDER BY scored_at DESC LIMIT 1")
                ).fetchone()
                if row:
                    latest_run = {
                        "run_id": row[0],
                        "model_version": row[1],
                        "scored_at": row[2].isoformat() if row[2] else None,
                    }
        except Exception:
            pass
        return {
            "service": settings.service_name,
            "model_version": meta.get("model_version", settings.model_version),
            "metadata": meta,
            "latest_scoring_run": latest_run,
        }

    @app.get("/metrics")
    def metrics(request: Request):
        refresh_anomaly_gauges(request.app.state.db_engine)
        return Response(
            content=generate_latest(request.app.state.metrics_registry),
            media_type=CONTENT_TYPE_LATEST,
        )

    return app


app = create_app()
