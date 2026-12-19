"""Structured logging for degraded Context Engine stages (S5; D3).

The Context Engine cannot import the API logging helpers, so this module keeps
its own small sanitizer with the same control-character neutralization and
length bound. A failed stage emits one warning carrying only the channel name,
the error class and sanitized tenant/project identifiers: never the exception
message or the query. Its traceback is logged separately at debug level. A
failing logging pipeline is swallowed: callers degrade regardless.
"""

from __future__ import annotations

import re

import structlog

CHANNEL_UNAVAILABLE_EVENT = "context.channel_unavailable"
_MAX_LOG_VALUE_LENGTH = 128
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f]")

logger = structlog.get_logger("mnemora.context_engine")


def sanitize_log_value(value: object) -> str | None:
    """Bound and neutralize control characters in a logged context value."""
    if value is None:
        return None
    text = value if isinstance(value, str) else str(value)
    return _CONTROL_CHARACTERS.sub("?", text)[:_MAX_LOG_VALUE_LENGTH]


def log_channel_unavailable(
    *,
    channel: str,
    exc: Exception,
    tenant_id: str,
    project_id: str,
) -> None:
    """Log one sanitized warning for a failed stage and a debug traceback.

    Logging is best-effort: any failure raised by the logging pipeline is
    swallowed so a degraded stage still degrades instead of failing the build.
    """
    try:
        logger.warning(
            CHANNEL_UNAVAILABLE_EVENT,
            channel=channel,
            error_class=type(exc).__name__,
            tenant_id=sanitize_log_value(tenant_id),
            project_id=sanitize_log_value(project_id),
        )
        logger.debug(CHANNEL_UNAVAILABLE_EVENT, channel=channel, exc_info=exc)
    except Exception:
        return


__all__ = [
    "CHANNEL_UNAVAILABLE_EVENT",
    "log_channel_unavailable",
    "sanitize_log_value",
]
