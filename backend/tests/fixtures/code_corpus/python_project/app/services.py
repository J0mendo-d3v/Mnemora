"""Application services."""

from .models import User


class ConsoleNotifier:
    """Notifier writing to stdout."""

    def notify(self, message: str) -> None:
        """Print the message."""
        print(message)


class FileNotifier:
    """Notifier that stores messages."""

    def notify(self, message: str) -> None:
        """Keep the message in memory."""
        return None


class UserService(ConsoleNotifier, FileNotifier):
    """Service coordinating users and notifications."""

    def announce(self, message: str) -> None:
        """Announce a message."""
        self.notify(message)
        self.publish(message)

    def publish(self, message: str) -> None:
        """Publish a message."""
        return None


def build_user(name: str) -> User:
    """Build a user from a name."""
    return User(name)
