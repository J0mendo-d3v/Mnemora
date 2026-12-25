"""Domain models for the golden fixture project."""

DEFAULT_LIMIT = 25


class User:
    """A named user with a normalised display name."""

    def __init__(self, name: str) -> None:
        self.name = name

    def display_name(self) -> str:
        return self.name.strip()


def build_user(name: str) -> User:
    """Build one user from a raw name."""
    return User(name)
