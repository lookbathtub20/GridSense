import logging
import uuid
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.observability import ERROR_COUNT

logger = logging.getLogger("gridsense.forecast.errors")

_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    500: "INTERNAL_SERVER_ERROR",
    503: "SERVICE_UNAVAILABLE",
}


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code, self.code, self.message = status_code, code, message
        super().__init__(message)


def _resolve_request_id(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    if not rid:
        rid = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = rid
    return rid


def _envelope(request: Request, status: int, code: str, message: str) -> JSONResponse:
    rid = _resolve_request_id(request)
    ERROR_COUNT.labels(service="forecast", status_class=f"{status // 100}xx", code=code).inc()
    return JSONResponse(
        status_code=status,
        headers={"X-Request-ID": rid},
        content={"code": code, "message": message, "request_id": rid},
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api(request: Request, exc: ApiError):
        return _envelope(request, exc.status_code, exc.code, exc.message)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        code = _CODES.get(exc.status_code, f"HTTP_{exc.status_code}")
        return _envelope(request, exc.status_code, code, str(exc.detail))

    @app.exception_handler(HTTPException)
    async def _fastapi_http(request: Request, exc: HTTPException):
        code = _CODES.get(exc.status_code, f"HTTP_{exc.status_code}")
        return _envelope(request, exc.status_code, code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        msg = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        return _envelope(request, 422, "VALIDATION_ERROR", msg)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        rid = _resolve_request_id(request)
        logger.exception("Unhandled exception [request_id=%s]: %s", rid, exc)
        return _envelope(request, 500, "INTERNAL_SERVER_ERROR", "Internal server error")
