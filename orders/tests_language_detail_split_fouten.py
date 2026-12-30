"""Foutmeldingen van het splitsen van een bestelling in vier talen (BO04T064 t/m BO04T066)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from django.utils import timezone, translation

from api.serializers.order_split import SplitPreviewSerializer
from orders.services.order_split import OrderSplitService
from orders.tests_language_hulp import BestellingTaalTestCase

STATUS = {
    "nl": "Kan alleen orders met status 'pending' of 'processing' splitsen (huidig: cancelled).",
    "en": "Only orders with status 'pending' or 'processing' can be split (current: cancelled).",
    "de": "Nur Bestellungen mit dem Status 'pending' oder 'processing' können geteilt werden (aktuell: cancelled).",
    "fr": "Seules les commandes au statut 'pending' ou 'processing' peuvent être scindées (actuel : cancelled).",
}
GEEN_REGELS = {
    "nl": "Aantal nieuwe bestellingen moet tussen 2 en 4 zijn",
    "en": "The number of new orders must be between 2 and 4",
    "de": "Die Anzahl neuer Bestellungen muss zwischen 2 und 4 liegen",
    "fr": "Le nombre de nouvelles commandes doit être compris entre 2 et 4",
}
GEEN_POSITIES = {
    "nl": "Order heeft geen orderregels om te splitsen",
    "en": "The order has no order lines to split",
    "de": "Die Bestellung hat keine Bestellpositionen zum Teilen",
    "fr": "La commande n’a aucune ligne à scinder",
}
VERLEDEN = {
    "nl": "Pickup-datum mag niet in het verleden liggen (child 1).",
    "en": "Pickup date must not be in the past (part 1).",
    "de": "Das Abholdatum darf nicht in der Vergangenheit liegen (Teil 1).",
    "fr": "La date de retrait ne peut pas être dans le passé (partie 1).",
}


class SplitFoutenTaalTests(BestellingTaalTestCase):
    def test_servicefouten_per_taal(self) -> None:
        geannuleerd = self.maak_bestelling(order_number="2320", status="cancelled")
        leeg = self.maak_bestelling(order_number="2321")
        dienst = OrderSplitService()
        for taal in STATUS:
            with self.subTest(taal=taal), translation.override(taal):
                antwoord = dienst.validate_split_allocation(geannuleerd, 5, {}, {})
                self.assertEqual(antwoord["errors"], [STATUS[taal]])
                antwoord = dienst.validate_split_allocation(
                    self.maak_bestelling(order_number=f"23{taal}"), 5, {}, {}
                )
                self.assertIn(GEEN_REGELS[taal], antwoord["errors"])
                antwoord = dienst.execute_split(leeg, 2, {}, {})
                self.assertEqual(antwoord["errors"], [GEEN_POSITIES[taal]])

    def test_serializerfout_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="2322")
        gisteren = (timezone.localdate() - timedelta(days=1)).isoformat()
        for taal, tekst in VERLEDEN.items():
            serializer = SplitPreviewSerializer(
                data={
                    "child_count": 2,
                    "allocations": {},
                    "child_pickup_dates": {"1": gisteren, "2": gisteren},
                },
                context={"order": order, "request": SimpleNamespace(tenant=self.tenant)},
            )
            with self.subTest(taal=taal), translation.override(taal):
                self.assertFalse(serializer.is_valid())
                fouten = [str(f) for f in serializer.errors["child_pickup_dates"]]
                self.assertTrue(any(f.startswith(tekst[:30]) for f in fouten), fouten)
