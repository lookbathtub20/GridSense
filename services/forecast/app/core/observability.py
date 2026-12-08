import logging
import time
import uuid

from prometheus_client import Counter, Gauge
from starlette.middleware.base import BaseHTTPMiddleware

ERROR_COUNT = Counter(
    "gridsense_http_errors_total",
    "Total HTTP error responses",
    ["service", "status_class", "code"],
)

DEPENDENCY_UP = Gauge(
    "gridsense_dependency_up",
    "Dependency reachability (1=up, 0=down)",
    ["dependency"],
)

MODEL_INFO = Gauge(
    "forecast_model_info",
    "Loaded forecast model version",
    ["model_version"],
)

FORECAST_WAPE = Gauge(
    "gridsense_forecast_wape",
    "Forecast WAPE percentage by feeder and model version",
    ["feeder_id", "model_version"],
)

log = logging.getLogger("forecast.http")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Propagates X-Request-ID and emits structured JSON request logs."""

    async def dispatch(self, request, call_next):
        rid = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = rid
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            dur = time.perf_counter() - start
            log.info(
                "request",
                extra={
                    "ctx": {
                        "request_id": rid,
                        "method": request.method,
                        "path": request.url.path,
                        "status": status,
                        "duration_ms": round(dur * 1000, 1),
                    }
                },
            )


def refresh_forecast_gauges(repo, bundle) -> None:
    """Safely update dependency and per-feeder WAPE gauges for /metrics."""
    pg_ok = False
    try:
        repo.ping()
        pg_ok = True
        if hasattr(repo, "read_latest_wape"):
            for feeder_id, model_version, wape in repo.read_latest_wape():
                FORECAST_WAPE.labels(feeder_id=str(feeder_id), model_version=str(model_version)).set(float(wape))
    except Exception:
        pg_ok = False
    DEPENDENCY_UP.labels(dependency="postgres").set(1 if pg_ok else 0)
    if bundle is not None:
        MODEL_INFO.labels(model_version=bundle.version).set(1)
