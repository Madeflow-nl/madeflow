"""Dagblokjes van de afhaallocatie in de paginataal (44T009); NL woordelijk gelijk."""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.utils import translation
from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation

VERWACHT = {
    "nl": (["vrijdag"], ["ma", "wo", "za"]),
    "en": (["Friday"], ["Mo", "We", "Sa"]),
    "de": (["Freitag"], ["Mo", "Mi", "Sa"]),
    "fr": (["vendredi"], ["Lu", "Me", "Sa"]),
}


class DagblokjesTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()
        self.een = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt", is_active=True, open_days=[5]
        )
        self.drie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True, open_days=[1, 3, 6]
        )

    def test_labels_in_de_actieve_taal(self) -> None:
        for taal, (een, drie) in VERWACHT.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(self.een.open_day_labels, een)
                self.assertEqual(self.drie.open_day_labels, drie)

    def test_api_volgt_de_paginataal(self) -> None:
        for taal, (een, drie) in VERWACHT.items():
            with self.subTest(taal=taal):
                client = APIClient()
                client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
                data = client.get("/api/pickup-locations/").json()
                labels = {loc["id"]: loc["open_day_labels"] for loc in data}
                self.assertEqual(labels[self.een.id], een)
                self.assertEqual(labels[self.drie.id], drie)

    def test_opgeslagen_dagen_ongewijzigd(self) -> None:
        """Alleen weergave: ``open_days`` blijft ISO-weekdagen, ook na een vertaalde render."""
        with translation.override("fr"):
            _ = self.drie.open_day_labels
        self.drie.refresh_from_db()
        self.assertEqual(self.drie.open_days, [1, 3, 6])
