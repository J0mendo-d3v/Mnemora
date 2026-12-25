"""Order placement use case for the golden fixture project."""

from app.models import DEFAULT_LIMIT, build_user


class OrderService:
    """Places orders for one user."""

    def place_order(self, user_name: str, quantity: int) -> dict[str, object]:
        user = build_user(user_name)
        return {
            "user": user.display_name(),
            "quantity": quantity,
            "limit": DEFAULT_LIMIT,
        }


def place_order(user_name: str, quantity: int) -> dict[str, object]:
    """Place one order through the order service."""
    return OrderService().place_order(user_name, quantity)
