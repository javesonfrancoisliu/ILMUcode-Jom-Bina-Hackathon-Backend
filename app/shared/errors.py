import structlog
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.shared.logging import get_trace_id

HTTP_STATUS_CODES: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    402: "QUOTA_EXCEEDED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
}

error_logger = structlog.get_logger("rentaja.errors")


class ErrorEnvelope(BaseModel):
    code: str
    message: str
    details: dict[str, object] | None = None
    trace_id: str


class AppError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, object] | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        super().__init__(message)


def error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, object] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> JSONResponse:
    trace_id = get_trace_id(request)
    headers = dict(extra_headers) if extra_headers else {}
    headers["X-Trace-Id"] = trace_id
    encoded_details = jsonable_encoder(details) if details is not None else None
    envelope = ErrorEnvelope(
        code=code,
        message=message,
        details=encoded_details,
        trace_id=trace_id,
    )
    return JSONResponse(
        status_code=status_code,
        content=envelope.model_dump(),
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return error_response(
            request=request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        return error_response(
            request=request,
            status_code=422,
            code="VALIDATION_ERROR",
            message="Request validation failed.",
            details={"errors": jsonable_encoder(exc.errors())},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        code = HTTP_STATUS_CODES.get(exc.status_code, "HTTP_ERROR")
        return error_response(
            request=request,
            status_code=exc.status_code,
            code=code,
            message=str(exc.detail),
            details=None,
            extra_headers=dict(exc.headers) if exc.headers else None,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        trace_id = get_trace_id(request)
        error_logger.exception(
            "unhandled_exception",
            trace_id=trace_id,
            method=request.method,
            path=request.url.path,
            exc_info=exc,
        )
        return error_response(
            request=request,
            status_code=500,
            code="INTERNAL_ERROR",
            message="Internal server error.",
            details=None,
        )
