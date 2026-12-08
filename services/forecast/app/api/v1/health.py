from fastapi import APIRouter, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.core.errors import ApiError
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
    except Exception as exc:  # noqa: BLE001
        problems.append(f"database: {type(exc).__name__}")
    if problems:
        raise ApiError(503, "not_ready", "; ".join(problems))
    return {"status": "ready", "model_version": bundle.version}


@router.get("/model-info", response_model=ModelInfo)
def model_info(request: Request):
    b = request.app.state.bundle
    return ModelInfo(model_version=b.version, data_version=b.cfg.get("data_version"), source=b.source,
                     loaded_at=b.loaded_at, L=b.cfg["L"], H=b.cfg["H"], feeders=b.cfg["feeders"],
                     split=b.cfg.get("split"))


@router.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
