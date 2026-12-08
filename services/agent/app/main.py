from contextlib import asynccontextmanager
import uuid

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest
from prometheus_fastapi_instrumentator import Instrumentator

from app.api.v1.agent import router as agent_router
from app.clients.peer_clients import PeerServiceClients
from app.core.config import settings
from app.core.errors import register_error_handlers
from app.repositories.agent_repo import AgentRepo
from app.services.triage_service import TriageService


@asynccontextmanager
async def lifespan(app: FastAPI):
    if getattr(app.state, "triage_service", None) is None:
        repo = AgentRepo(settings.database_url)
        repo.ensure_schema()
        clients = PeerServiceClients()
        app.state.repo = repo
        app.state.triage_service = TriageService(repo=repo, clients=clients)
    yield


def create_app(
    triage_service: TriageService | None = None,
    metrics_registry: CollectorRegistry | None = None,
) -> FastAPI:
    app = FastAPI(
        title="GridSense Operations Agent API",
        version=settings.service_version,
        lifespan=lifespan,
    )
    if triage_service is not None:
        app.state.triage_service = triage_service
        app.state.repo = triage_service.repo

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

    app.include_router(agent_router, prefix="/api/v1")

    @app.get("/health")
    def health():
        return {"status": "alive"}

    @app.get("/ready")
    def ready(request: Request):
        svc = getattr(request.app.state, "triage_service", None)
        if svc is None:
            raise HTTPException(status_code=503, detail="Agent service not initialized")
        try:
            svc.repo.ping()
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Database unavailable: {type(exc).__name__}")
        return {"status": "ready", "model_version": settings.model_version}

    @app.get("/model-info")
    def model_info():
        return {
            "service": settings.service_name,
            "model_version": settings.model_version,
            "peer_timeout_seconds": settings.peer_timeout_seconds,
            "max_tool_calls": settings.max_tool_calls,
            "priority_tiers": ["P1_CRITICAL", "P2_HIGH", "P3_MEDIUM", "P4_LOW"],
            "human_approval_required": True,
        }

    @app.get("/metrics")
    def metrics(request: Request):
        reg = getattr(request.app.state, "metrics_registry", REGISTRY)
        return Response(content=generate_latest(reg), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
