"""HTTP API layer: FastAPI adapters. Routers stay thin; business logic lives in contexts."""

from mnemora.api.app import create_app

__all__ = ["create_app"]
