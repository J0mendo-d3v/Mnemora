"""Uniform HTTP error shaping for API validation failures (S7)."""

from collections.abc import Mapping, Sequence
from typing import Any

import structlog
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError

from mnemora.memory.errors import MemoryStorageUnavailableError

logger = structlog.get_logger("mnemora.api")
RETRY_AFTER_SECONDS = "1"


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
    return JSONResponse(
        status_code=503,
        content={"detail": str(exc)},
        headers={"Retry-After": RETRY_AFTER_SECONDS},
    )


async def unexpected_exception_handler(_request: Request, exc: Exception) -> Response:
    """Log unexpected failures without leaking paths/content and return generic 500."""
    logger.error("unhandled_request_error", error_type=type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "internal error"})
