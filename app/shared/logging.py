import logging
import re
import time
from collections.abc import Awaitable, Callable
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request, Response

TRACE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
QUIET_PROBE_PATHS = frozenset({"/", "/healthz"})
PROBE_SLOW_MS = 250.0


class HealthProbeAccessFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        is_probe = (
            '"GET /healthz ' in message
            or '"HEAD /healthz ' in message
            or '"GET / HTTP' in message
            or '"HEAD / HTTP' in message
        )
        return not (is_probe and " 200 " in f"{message} ")


def _install_uvicorn_probe_filter() -> None:
    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(flt, HealthProbeAccessFilter) for flt in access_logger.filters):
        access_logger.addFilter(HealthProbeAccessFilter())


def configure_logging() -> None:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        cache_logger_on_first_use=False,
    )
    _install_uvicorn_probe_filter()


def _resolve_trace_id(request: Request) -> str:
    header_value = request.headers.get("x-trace-id", "").strip()
    if TRACE_ID_PATTERN.match(header_value):
        return header_value
    return f"req_{uuid4().hex}"


def get_trace_id(request: Request) -> str:
    existing = getattr(request.state, "trace_id", None)
    if isinstance(existing, str) and existing:
        return existing
    generated = _resolve_trace_id(request)
    request.state.trace_id = generated
    return generated


def register_trace_middleware(app: FastAPI) -> None:
    logger = structlog.get_logger("rentaja.http")

    @app.middleware("http")
    async def trace_id_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        trace_id = _resolve_trace_id(request)
        request.state.trace_id = trace_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(trace_id=trace_id)
        started_at = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Trace-Id"] = trace_id
            return response
        finally:
            latency_ms = round((time.perf_counter() - started_at) * 1000, 2)
            should_log = (
                request.url.path not in QUIET_PROBE_PATHS
                or status_code >= 400
                or latency_ms >= PROBE_SLOW_MS
            )
            if should_log:
                logger.info(
                    "request_completed",
                    trace_id=trace_id,
                    method=request.method,
                    path=request.url.path,
                    status_code=status_code,
                    latency_ms=latency_ms,
                )
            structlog.contextvars.clear_contextvars()
