"""Validatieteksten van de wijzig-API in de taal van de klant (tekstbatch 51T013)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import timedelta

from django.test import override_settings
from django.utils import timezone

from orders.models import Order
from shop.tests_language_wijzigpagina import _WijzigBasis


@override_settings(ALLOWED_HOSTS=["*"])
class WijzigvalidatieTests(_WijzigBasis):
    """Dezelfde weigering in vier talen; de vertaling verandert nooit de uitkomst."""

    def post(self, taal: str, pad: str, data: Mapping[str, object]) -> str:
        self.customer.language_preference = taal
        self.customer.save(update_fields=["language_preference"])
        self.client.force_login(self.klant)
        response = self.client.post(
            f"/api/orders/edit/{self.order.pk}/{pad}/",
            json.dumps(data),
            content_type="application/json",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(response.status_code, 400, response.content)
        return json.dumps(response.json(), ensure_ascii=False)

    def check(self, pad: str, data: Mapping[str, object], verwacht: dict[str, str]) -> None:
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal, pad=pad):
                self.assertIn(tekst, self.post(taal, pad, data))

    def test_datum_in_het_verleden(self) -> None:
        gisteren = (timezone.localdate() - timedelta(days=1)).isoformat()
        self.check(
            "pickup-date",
            {"pickup_date": gisteren},
            {
                "nl": "Datum mag niet in het verleden liggen.",
                "en": "The date can’t be in the past.",
                "de": "Das Datum darf nicht in der Vergangenheit liegen.",
                "fr": "La date ne peut pas être dans le passé.",
            },
        )

    def test_lopende_betaling_op_alle_drie_de_ingangen(self) -> None:
        self.betaling_bezig()
        verwacht = {
            "nl": "Er loopt een betaling voor een eerdere wijziging. Wacht tot die afgerond is.",
            "en": "A payment for an earlier change is still in progress.",
            "de": "Für eine frühere Änderung läuft noch eine Zahlung.",
            "fr": "Un paiement pour une modification précédente est en cours.",
        }
        dag = (timezone.localdate() + timedelta(days=8)).isoformat()
        self.check("pickup-date", {"pickup_date": dag}, verwacht)
        self.check("lines", {"lines": []}, verwacht)
        self.check("location", {"pickup_location_id": self.order.pickup_location_id}, verwacht)

    def test_onbekend_product_en_locatie(self) -> None:
        self.check(
            "lines",
            {"lines": [{"product_id": 987654, "quantity": 1}]},
            {
                "nl": "Product 987654 bestaat niet of is niet beschikbaar.",
                "en": "Product 987654 does not exist or is not available.",
                "de": "Produkt 987654 existiert nicht oder ist nicht verfügbar.",
                "fr": "Le produit 987654 n’existe pas ou n’est pas disponible.",
            },
        )
        self.check(
            "location",
            {"pickup_location_id": 987654},
            {
                "nl": "Locatie bestaat niet of is niet beschikbaar.",
                "en": "This collection point does not exist or is not available.",
                "de": "Dieser Abholort existiert nicht oder ist nicht verfügbar.",
                "fr": "Ce point de retrait n’existe pas ou n’est pas disponible.",
            },
        )

    def test_niet_meer_te_wijzigen_blijft_geweigerd(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(status="cancelled")
        self.check(
            "lines",
            {"lines": []},
            {
                "nl": "Deze bestelling kan niet meer gewijzigd worden.",
                "en": "This order can no longer be changed.",
                "de": "Diese Bestellung kann nicht mehr geändert werden.",
                "fr": "Cette commande ne peut plus être modifiée.",
            },
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")
