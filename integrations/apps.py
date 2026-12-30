from __future__ import annotations

from django.apps import AppConfig


class IntegrationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "integrations"
    verbose_name = "Integraties (externe systemen)"

    def ready(self) -> None:
        # COMMIT_6: hier wordt de Product-post_save-receiver geconnect
        # (integrations/signals.py) die een product-wijziging async naar
        # Lightspeed pusht. Nu nog leeg: het skelet draagt nog geen logica.
        pass
