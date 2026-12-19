"""Uniform HTTP error shaping for API validation failures (S7)."""

import re
from collections.abc import Callable, Coroutine, Mapping, Sequence
from typing import Any

import structlog
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.memory.errors import MemoryStorageUnavailableError

logger = structlog.get_logger("mnemora.api")
RETRY_AFTER_SECONDS = "1"
BUSY_STORAGE_DETAIL = "memory storage is busy; retry later"
_MAX_LOG_VALUE_LENGTH = 128
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def busy_storage_response(detail: str = BUSY_STORAGE_DETAIL) -> JSONResponse:
    """Return the retryable 503 body with Retry-After."""
    return JSONResponse(
        status_code=503,
        content={"detail": detail},
        headers={"Retry-After": RETRY_AFTER_SECONDS},
    )


def sanitize_log_value(value: object) -> str | None:
    """Bound and neutralize control characters in a logged request value."""
    if value is None:
        return None
    text = value if isinstance(value, str) else str(value)
    return _CONTROL_CHARACTERS.sub("?", text)[:_MAX_LOG_VALUE_LENGTH]


def format_validation_errors(errors: Sequence[Mapping[str, Any]]) -> str:
    """Render FastAPI/Pydantic validation errors as one deterministic message."""
    parts: list[str] = []
    for error in errors:
        loc = ".".join(str(part) for part in error.get("loc", ()))
        message = str(error.get("msg", "invalid value"))
        parts.append(f"{loc}: {message}" if loc else message)
    return "; ".join(parts) or "invalid request"


async def validation_exception_handler(_request: Request, exc: Exception) -> Response:
    """Return request validation failures in the shared `{"detail": str}` shape."""
    if not isinstance(exc, RequestValidationError):
        raise exc
    return JSONResponse(
        status_code=422,
        content={"detail": format_validation_errors(exc.errors())},
    )


def search_query_error_detail(exc: ValidationError) -> str:
    """Render SearchQuery failures with the HTTP `query.<param>` location prefix."""
    errors: list[dict[str, Any]] = []
    for error in exc.errors():
        loc = tuple(str(part) for part in error.get("loc", ()))
        if loc:
            field = "q" if loc[0] == "query" else loc[0]
            mapped_loc: tuple[str, ...] = ("query", field, *loc[1:])
        else:
            mapped_loc = ("query",)
        errors.append({"loc": mapped_loc, "msg": str(error.get("msg", "invalid value"))})
    return format_validation_errors(errors)


async def storage_unavailable_exception_handler(_request: Request, exc: Exception) -> Response:
    """Return retryable storage lock failures as 503 with Retry-After."""
    if not isinstance(exc, MemoryStorageUnavailableError):
        raise exc
    return busy_storage_response(str(exc))


def request_log_context(request: Request, *, route_name: str | None = None) -> dict[str, object]:
    """Build safe structured log fields: route, method and project/tenant ids."""
    route = request.scope.get("route")
    resolved_route: object = route_name or getattr(route, "name", None)
    if not isinstance(resolved_route, str):
        resolved_route = getattr(resolved_route, "__name__", None)
    project_id = request.path_params.get("project_id")
    if project_id is None:
        project_id = request.query_params.get("project_id")
    tenant_id = getattr(request.state, "tenant_id", None)
    return {
        "route": sanitize_log_value(resolved_route or "unknown"),
        "method": sanitize_log_value(request.method),
        "project_id": sanitize_log_value(project_id),
        "tenant_id": sanitize_log_value(tenant_id),
    }


async def unexpected_exception_handler(request: Request, exc: Exception) -> Response:
    """Log unexpected failures with traceback and return the generic 500 body."""
    logger.exception(
        "unhandled_request_error",
        error_type=type(exc).__name__,
        **request_log_context(request),
    )
    return JSONResponse(status_code=500, content={"detail": "internal error"})


class SanitizedErrorAPIRoute(APIRoute):
    """Map unexpected endpoint failures to a generic logged 500 body."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()
        route_name = self.name

        async def handler(request: Request) -> Response:
            try:
                with translate_storage_errors():
                    return await original(request)
            except (
                StarletteHTTPException,
                RequestValidationError,
                MemoryStorageUnavailableError,
            ):
                raise
            except Exception as exc:
                logger.exception(
                    "api_endpoint_internal_error",
                    error_type=type(exc).__name__,
                    **request_log_context(request, route_name=route_name),
                )
                return JSONResponse(status_code=500, content={"detail": "internal error"})

        return handler
