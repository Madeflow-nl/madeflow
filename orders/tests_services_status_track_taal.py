"""`status_naam`: het statuslabel volgt de actieve taal (BO04T028)."""

from __future__ import annotations

from django.test import SimpleTestCase
from django.utils import translation

from orders.services.status_track import status_naam


class StatusNaamTests(SimpleTestCase):
    def test_label_per_taal_en_onbekende_status(self) -> None:
        verwacht = {"nl": "Afgerond", "en": "Completed", "de": "Abgeschlossen", "fr": "Terminée"}
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(status_naam("completed"), tekst)
        self.assertEqual(status_naam("onbekend"), "onbekend")
