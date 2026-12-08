from contextlib import asynccontextmanager
from pathlib import Path
import uuid

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest
from prometheus_fastapi_instrumentator import Instrumentator

from app.api.v1.knowledge import router as knowledge_router
from app.core.config import resolve_docs_dir, settings
from app.core.errors import register_error_handlers
from app.rag.ingest import build_hybrid_index
from app.rag.retriever import HybridRagEngine


@asynccontextmanager
async def lifespan(app: FastAPI):
    if getattr(app.state, "rag_engine", None) is None:
        idx_dir = Path(settings.index_dir)
        docs_dir = resolve_docs_dir(settings.docs_dir)
        if not (idx_dir / "index_manifest.json").exists() and docs_dir.exists():
            build_hybrid_index(docs_dir=docs_dir, index_dir=idx_dir)
        if (idx_dir / "index_manifest.json").exists():
            app.state.rag_engine = HybridRagEngine(idx_dir)
        else:
            app.state.rag_engine = None
    yield


def create_app(rag_engine=None, metrics_registry: CollectorRegistry | None = None) -> FastAPI:
    app = FastAPI(
        title="GridSense Knowledge API",
        version=settings.service_version,
        lifespan=lifespan,
    )
    if rag_engine is not None:
        app.state.rag_engine = rag_engine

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

    app.include_router(knowledge_router, prefix="/api/v1")

    @app.get("/health")
    def health():
        return {"status": "alive"}

    @app.get("/ready")
    def ready(request: Request):
        eng = getattr(request.app.state, "rag_engine", None)
        if eng is None or not eng.chunks:
            raise HTTPException(status_code=503, detail="Knowledge RAG index not loaded")
        return {
            "status": "ready",
            "index_version": eng.index_version,
            "n_chunks": len(eng.chunks),
            "active_documents": len(eng.manifest.get("active_documents", [])),
        }

    @app.get("/model-info")
    def model_info(request: Request):
        eng = getattr(request.app.state, "rag_engine", None)
        if eng is None:
            return {
                "service": settings.service_name,
                "index_version": settings.index_version,
                "loaded": False,
            }
        return {
            "service": settings.service_name,
            "index_version": eng.index_version,
            "embedding_model": eng.manifest.get("embedding_model"),
            "reranker_model": eng.manifest.get("reranker_model"),
            "bm25_enabled": True,
            "n_chunks": len(eng.chunks),
            "active_documents": [d["source_file"] for d in eng.manifest.get("active_documents", [])],
            "excluded_documents": [
                d["source_file"] for d in eng.manifest.get("excluded_documents", [])
            ],
            "rerank_threshold": eng.rerank_threshold,
        }

    @app.get("/metrics")
    def metrics(request: Request):
        reg = getattr(request.app.state, "metrics_registry", REGISTRY)
        return Response(content=generate_latest(reg), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
