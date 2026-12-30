from __future__ import annotations

from django.apps import AppConfig


class RecurringOrdersConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "recurring_orders"
    verbose_name = "Herhaalde bestellingen"

    def ready(self) -> None:
        # Eenmalige extra's volgen hun orderregel (extra_regel_bewaking).
        from recurring_orders import signals  # noqa: F401
