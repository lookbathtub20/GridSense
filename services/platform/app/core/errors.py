import logging
import uuid
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.metrics import ERROR_COUNT

logger = logging.getLogger("gridsense.platform.errors")

STATUS_CODE_MAP = {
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


def _resolve_request_id(request: Request) -> str:
    req_id = getattr(request.state, "request_id", None)
    if not req_id:
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = req_id
    return req_id


def _error_response(request: Request, status_code: int, code: str, message: str) -> JSONResponse:
    req_id = _resolve_request_id(request)
    status_class = f"{status_code // 100}xx"
    ERROR_COUNT.labels(service="platform", status_class=status_class, code=code).inc()
    return JSONResponse(
        status_code=status_code,
        content={
            "code": code,
            "message": message,
            "request_id": req_id,
        },
        headers={"X-Request-ID": req_id},
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def starlette_http_exception_handler(request: Request, exc: StarletteHTTPException):
        code = STATUS_CODE_MAP.get(exc.status_code, f"HTTP_{exc.status_code}")
        return _error_response(request, exc.status_code, code, str(exc.detail))

    @app.exception_handler(HTTPException)
    async def fastapi_http_exception_handler(request: Request, exc: HTTPException):
        code = STATUS_CODE_MAP.get(exc.status_code, f"HTTP_{exc.status_code}")
        return _error_response(request, exc.status_code, code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        return _error_response(request, 422, "VALIDATION_ERROR", str(exc.errors()))

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        req_id = _resolve_request_id(request)
        logger.exception("Unhandled exception [request_id=%s]: %s", req_id, exc)
        return _error_response(request, 500, "INTERNAL_SERVER_ERROR", "Internal server error")
