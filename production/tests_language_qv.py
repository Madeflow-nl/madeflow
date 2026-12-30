"""Meldingen van de kopieer-modal en de bestellerslijst in vier talen (BO03T013)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from production.tests_language_hulp import ProductieTaalTestCase

TOEKOMST = {
    "nl": "Je kunt alleen kopiëren van vandaag of een eerdere dag.",
    "en": "You can only copy from today or an earlier day.",
    "de": "Du kannst nur von heute oder einem früheren Tag kopieren.",
    "fr": "Vous ne pouvez copier qu’à partir d’aujourd’hui ou d’un jour antérieur.",
}
LEEG = {
    "nl": "staan geen extra's om te kopiëren.",
    "en": "There are no extras to copy on ",
    "de": "gibt es keine Extras zum Kopieren.",
    "fr": "Il n’y a aucun supplément à copier le ",
}
DATUM = {
    "nl": "Ongeldig datumformaat: x",
    "en": "Invalid date format: x",
    "de": "Ungültiges Datumsformat: x",
    "fr": "Format de date invalide : x",
}


@override_settings(ALLOWED_HOSTS=["*"])
class KopieerMeldingenTaalTests(ProductieTaalTestCase):
    def _kopieer(self, taal: str, bron: int, doel: int) -> dict[str, Any]:
        vandaag = timezone.localdate()
        response = self.client_voor(taal).post(
            reverse("production:copy_stock"),
            {
                "source_date": (vandaag + timedelta(days=bron)).isoformat(),
                "target_date": (vandaag + timedelta(days=doel)).isoformat(),
                "voorbeeld": True,
            },
            content_type="application/json",
        )
        return dict(response.json())

    def test_formulierfout_per_taal(self) -> None:
        for taal, tekst in TOEKOMST.items():
            with self.subTest(taal=taal):
                self.assertEqual(self._kopieer(taal, 1, 2)["message"], tekst)

    def test_geen_extras_per_taal(self) -> None:
        for taal, tekst in LEEG.items():
            with self.subTest(taal=taal):
                self.assertIn(tekst, self._kopieer(taal, -1, 1)["message"])

    def test_datumfout_per_taal(self) -> None:
        for taal, tekst in DATUM.items():
            response = self.client_voor(taal).get(reverse("production:bestellers", args=["x", 1]))
            with self.subTest(taal=taal):
                self.assertEqual(response.json()["message"], tekst)
