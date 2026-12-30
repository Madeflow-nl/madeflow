"""
Shop app configuration.
"""

from __future__ import annotations

from django.apps import AppConfig


class ShopConfig(AppConfig):
    """Configuration for the shop app."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "shop"
    verbose_name = "Webshop"

    def ready(self) -> None:
        from shop import receivers  # noqa: F401  (IndexNow-meldingen bij wijzigingen)
