"""Invoice rendering use case for the golden fixture project."""

from app.models import build_user


def render_invoice(user_name: str) -> str:
    """Render the invoice line for one user."""
    user = build_user(user_name)
    return f"invoice for {user.display_name()}"


class InvoiceService:
    """Issues invoices for one user."""

    def issue(self, user_name: str) -> str:
        return render_invoice(user_name)
