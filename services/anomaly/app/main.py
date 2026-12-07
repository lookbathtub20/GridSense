import uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Response
from sqlalchemy import create_engine, text
from app.api.v1.anomalies import router as anomaly_router
from app.core.config import settings
from app.core.errors import register_error_handlers
 
 
@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.db_engine = create_engine(settings.database_url, pool_pre_ping=True)
    yield
    app.state.db_engine.dispose()
 
 
def create_app() -> FastAPI:
    app = FastAPI(title="GridSense Anomaly API", version="1.0.0", lifespan=lifespan)
    register_error_handlers(app)
 
    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = req_id
        response: Response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response
 
    app.include_router(anomaly_router, prefix="/api/v1")
 
    @app.get("/health")
    def health():
        return {"status": "alive"}
 
    @app.get("/ready")
    def ready(request: Request):
        with request.app.state.db_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ready"}
 
    @app.get("/model-info")
    def model_info():
        return {"service": "anomaly", "model_version": "anomaly-blend-v1"}
 
    return app
 
 
app = create_app()