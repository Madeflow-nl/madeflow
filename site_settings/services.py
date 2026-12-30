"""
Service functions for site settings.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import Tenant

from .models import BakerySettings


def get_bakery_settings(tenant: Tenant) -> BakerySettings:
    """
    Get the BakerySettings instance for the given tenant.

    If no instance exists, creates one with defaults.
    This is the recommended way to access bakery settings.

    Args:
        tenant: Tenant to get settings for.

    Returns:
        BakerySettings instance
    """
    return BakerySettings.load(tenant)
