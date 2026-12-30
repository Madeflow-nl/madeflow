"""Meldingen van de statusviews van de bestelling in vier talen (BO04T051, BO04T052)."""

from __future__ import annotations

from django.contrib.messages import get_messages
from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

BULK = {
    "nl": 'order(s) bijgewerkt naar status "Klaar voor afhaal".',
    "en": 'order(s) updated to status "Ready for collection".',
    "de": "Bestellung(en) auf Status „Bereit zur Abholung“ aktualisiert.",
    "fr": "commande(s) mise(s) à jour au statut « Prête à être retirée ».",
}
ENKEL = {
    "nl": 'Order status bijgewerkt naar "Klaar voor afhaal".',
    "en": 'Order status updated to "Ready for collection".',
    "de": "Bestellstatus auf „Bereit zur Abholung“ aktualisiert.",
    "fr": "Statut de la commande mis à jour : « Prête à être retirée ».",
}


@override_settings(ALLOWED_HOSTS=["*"])
class StatusMeldingenTaalTests(BestellingTaalTestCase):
    def test_bulkmelding_per_taal(self) -> None:
        for taal, tekst in BULK.items():
            order = self.maak_bestelling(order_number=f"3{taal}")
            antwoord = self.client_voor(taal).post(
                reverse("orders:bulk_update_status"),
                {"new_status": "ready_pickup", "order_ids": str(order.pk)},
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            with self.subTest(taal=taal):
                self.assertIn(tekst, antwoord.json()["message"])

    def test_enkele_statusmelding_per_taal(self) -> None:
        for taal, tekst in ENKEL.items():
            order = self.maak_bestelling(order_number=f"4{taal}")
            client = self.client_voor(taal)
            antwoord = client.post(
                reverse("orders:update_status", kwargs={"order_id": order.pk}),
                {"new_status": "ready_pickup"},
            )
            meldingen = [str(m) for m in get_messages(antwoord.wsgi_request)]
            with self.subTest(taal=taal):
                self.assertIn(tekst, meldingen)
