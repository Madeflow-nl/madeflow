"""Betaalwijzen en contactregels op de factuur in de documenttaal (COMMIT_65T006).

`_betaalwijze_tekst` noemt de betaalwijze in de actieve (document)taal; merknamen blijven.
De bedrijfsregels linksboven in de pdf-kop zeggen "Tel:"/"Email:" in dezelfde taal.
NL woordelijk gelijk.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase
from django.utils import translation

from orders.invoice_context import _betaalwijze_tekst
from orders.pdf.shared import _company_block_raw_lines

BETAALWIJZE = {
    "nl": ("Pin", "Contant", "Incasso", "Creditcard", "Online"),
    "en": ("Card", "Cash", "Direct debit", "Credit card", "Online"),
    "de": ("Karte", "Bar", "Lastschrift", "Kreditkarte", "Online"),
    "fr": ("Carte bancaire", "Espèces", "Prélèvement", "Carte de crédit", "En ligne"),
}
CONTACT = {
    "nl": ("Tel: 0612345678", "Email: info@example.com"),
    "en": ("Tel: 0612345678", "Email: info@example.com"),
    "de": ("Tel.: 0612345678", "E-Mail: info@example.com"),
    "fr": ("Tél. : 0612345678", "E-mail : info@example.com"),
}


def betaling(methode: str) -> SimpleNamespace:
    return SimpleNamespace(method=methode, amount=Decimal("3.50"))


class BetaalwijzenTalenTests(SimpleTestCase):
    def test_betaalwijze_in_de_documenttaal(self) -> None:
        for taal, namen in BETAALWIJZE.items():
            with self.subTest(taal=taal), translation.override(taal):
                gevonden = tuple(
                    _betaalwijze_tekst([betaling(m)])
                    for m in ("pin", "contant", "directdebit", "creditcard", "")
                )
                self.assertEqual(gevonden, namen)
                self.assertEqual(_betaalwijze_tekst([betaling("ideal")]), "iDEAL")

    def test_contactregels_in_de_documenttaal(self) -> None:
        instellingen = {"bakery_name": "Bakker", "phone": "0612345678", "email": "info@example.com"}
        for taal, regels in CONTACT.items():
            with self.subTest(taal=taal), translation.override(taal):
                ruw = [tekst for tekst, _vet in _company_block_raw_lines(None, instellingen)]
                for regel in regels:
                    self.assertIn(regel, ruw)
