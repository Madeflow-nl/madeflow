from __future__ import annotations

from django.apps import AppConfig


class KassaConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "kassa"

    def ready(self) -> None:
        # Import bij app-startup zodat post_save op Tenant -> KassaSettings werkt.
        from kassa import signals  # noqa: F401
