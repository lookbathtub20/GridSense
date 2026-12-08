from fastapi import APIRouter, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest

from app.core.errors import ApiError
from app.core.observability import DEPENDENCY_UP, refresh_forecast_gauges
from app.schemas.forecast import ModelInfo

router = APIRouter(tags=["ops"])


@router.get("/health")
def health():
    return {"status": "alive"}


@router.get("/ready")
def ready(request: Request):
    problems = []
    bundle = getattr(request.app.state, "bundle", None)
    if bundle is None:
        problems.append("model not loaded")
    try:
        request.app.state.repo.ping()
        DEPENDENCY_UP.labels(dependency="postgres").set(1)
    except Exception as exc:  # noqa: BLE001
        DEPENDENCY_UP.labels(dependency="postgres").set(0)
        problems.append(f"database: {type(exc).__name__}")
    if problems:
        raise ApiError(503, "SERVICE_UNAVAILABLE", "; ".join(problems))
    return {"status": "ready", "model_version": bundle.version, "checks": {"postgres": "ok", "model": "loaded"}}


@router.get("/model-info", response_model=ModelInfo)
def model_info(request: Request):
    b = request.app.state.bundle
    return ModelInfo(
        model_version=b.version,
        data_version=b.cfg.get("data_version"),
        source=b.source,
        loaded_at=b.loaded_at,
        L=b.cfg["L"],
        H=b.cfg["H"],
        feeders=b.cfg["feeders"],
        split=b.cfg.get("split"),
    )


@router.get("/metrics")
def metrics(request: Request):
    repo = getattr(request.app.state, "repo", None)
    bundle = getattr(request.app.state, "bundle", None)
    if repo is not None:
        refresh_forecast_gauges(repo, bundle)
    reg = getattr(request.app.state, "metrics_registry", REGISTRY)
    return Response(generate_latest(reg), media_type=CONTENT_TYPE_LATEST)
