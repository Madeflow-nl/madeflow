"""Template filters for production app."""

from __future__ import annotations

from typing import Any

from django import template

register = template.Library()


@register.filter
def lookup(dictionary: dict[str, Any], key: Any) -> Any:
    """Look up a key in a dictionary. Returns empty string if not found."""
    if isinstance(dictionary, dict):
        return dictionary.get(key, "")
    return ""
