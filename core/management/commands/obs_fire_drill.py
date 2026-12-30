"""Brandoefening voor de observability-keten: gooi een herkenbare backend-testfout
naar Sentry zodat het spoor (event met release + marker) bewezen kan worden.

Gebruik:

    python manage.py obs_fire_drill

Zonder ``SENTRY_DSN``: no-op met melding, faalt niet stil. De frontend-tegenhanger
is de staff-only ``?obs_test=1`` trigger in
``templates/backoffice/includes/_sentry_sdk.html``. Zie
``docs/features/observability.md`` voor het volledige brandoefening-recept.
"""

from __future__ import annotations

from typing import Any

import sentry_sdk
from django.conf import settings
from django.core.management.base import BaseCommand

# Herkenbare marker zodat het event in Sentry direct terug te vinden is.
OBS_FIRE_DRILL_MARKER = "OBS_FIRE_DRILL"


class Command(BaseCommand):
    help = "Gooi een herkenbare backend-testfout naar Sentry (observability-brandoefening)."

    def handle(self, *args: Any, **options: Any) -> None:
        dsn = getattr(settings, "SENTRY_DSN", "")
        if not dsn:
            self.stdout.write("Geen SENTRY_DSN: niets verstuurd (no-op).")
            return

        try:
            raise RuntimeError(
                f"{OBS_FIRE_DRILL_MARKER}: backend testfout (brandoefening observability)"
            )
        except RuntimeError:
            event_id = sentry_sdk.capture_exception()
        sentry_sdk.flush()
        self.stdout.write(
            f"Testfout verstuurd naar Sentry (marker {OBS_FIRE_DRILL_MARKER}, event {event_id})."
        )
