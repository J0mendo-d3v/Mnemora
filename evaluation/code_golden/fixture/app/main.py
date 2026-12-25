"""Command line entry point for the golden fixture project."""

from app.invoices import render_invoice
from app.orders import place_order


def main() -> str:
    """Run the order and invoice flow."""
    placed = place_order("ada", 2)
    return f"{placed['user']}: {render_invoice('ada')}"
