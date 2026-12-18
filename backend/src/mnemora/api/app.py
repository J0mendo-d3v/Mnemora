"""FastAPI application factory."""

import time

from fastapi import FastAPI

from mnemora.api.routers import health
from mnemora.config.settings import Settings, get_settings
from mnemora.logging import configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application and wire the HTTP routers."""
    config = settings or get_settings()
    configure_logging(config.log_level)

    app = FastAPI(title=config.app_name, version=config.version)
    app.state.version = config.version
    app.state.started_at = time.monotonic()
    app.include_router(health.router)
    return app
