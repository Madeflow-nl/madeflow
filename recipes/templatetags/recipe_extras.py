"""Custom template filters for recipe display."""

from __future__ import annotations

from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def format_grams(value: Decimal | float | int | None) -> str:
    """Format grams for display: sub-gram with 1 decimal, else whole number."""
    if value is None:
        return "0"
    n = float(value)
    if n == 0:
        return "0"
    if 0 < abs(n) < 1:
        return f"{n:.1f}"
    return str(round(n))
