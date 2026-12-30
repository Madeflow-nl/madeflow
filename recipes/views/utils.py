"""Shared utilities for recipe views."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext as _


def first_serializer_error(errors: dict[str, Any]) -> str:
    """Extract first human-readable error from DRF serializer errors."""
    for _field, messages in errors.items():
        if isinstance(messages, list):
            return str(messages[0])
        if isinstance(messages, dict):
            return first_serializer_error(messages)
    return _("Ongeldige invoer")
