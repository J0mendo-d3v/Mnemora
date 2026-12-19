"""Application entry point."""

import importlib

from app.models import DEFAULT_LIMIT as LIMIT
from app.services import build_user as create_user


def main() -> None:
    """Run the demo flow."""
    user = create_user("ada")
    print(user)
    print(LIMIT)
    dynamic = getattr(user, "greet")
    module = importlib.import_module("app.models")
    print(dynamic, module)
