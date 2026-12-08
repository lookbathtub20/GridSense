import logging
import time
import uuid

from prometheus_client import Counter, Gauge, Histogram
from starlette.middleware.base import BaseHTTPMiddleware

REQS = Counter("forecast_http_requests_total", "HTTP requests", ["method", "path", "status"])
LAT = Histogram("forecast_http_request_seconds", "HTTP latency", ["method", "path"])
MODEL_INFO = Gauge("forecast_model_info", "Loaded model version", ["model_version"])
log = logging.getLogger("forecast.http")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Request ID in/out, JSON access log, Prometheus metrics."""

    async def dispatch(self, request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        request.state.request_id = rid
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            route = request.scope.get("route")
            path = route.path if route else "unmatched"
            dur = time.perf_counter() - start
            REQS.labels(request.method, path, str(status)).inc()
            LAT.labels(request.method, path).observe(dur)
            log.info("request", extra={"ctx": {"request_id": rid, "method": request.method, "path": request.url.path,
                                               "status": status, "duration_ms": round(dur * 1000, 1)}})
