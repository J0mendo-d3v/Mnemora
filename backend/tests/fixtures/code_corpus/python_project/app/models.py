"""Domain models, constants and enums."""

from enum import Enum

DEFAULT_LIMIT = 10
registry: dict[str, int] = {}
type UserId = int


class Status(Enum):
    """Lifecycle status of a user."""

    ACTIVE = "active"
    DISABLED = "disabled"


class User:
    """A user of the application."""

    def __init__(self, name: str) -> None:
        """Store the user name."""
        self.name = name

    @property
    def display_name(self) -> str:
        """Return the display name."""
        return self.name

    def greet(self) -> str:
        """Return a greeting."""
        return f"hello {self.name}"
