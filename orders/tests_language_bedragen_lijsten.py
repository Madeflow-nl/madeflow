"""Bedragen boven 999 euro op de schermen onder Bestellingen, via het filter `bedrag` (NL-13b)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

GROOT = Decimal("1128.55")
TEKST = {"nl": "€ 1.128,55", "en": "€1,128.55"}


class BedragenLijstenTests(BestellingTaalTestCase):
    def test_dashboard_tegel_en_beide_secties(self) -> None:
        self.maak_bestelling(total=GROOT, is_seen=False)
        self.maak_bestelling(total=GROOT, fulfilment_type="delivery", pickup_date=None)
        for taal, tekst in TEKST.items():
            html = self.pagina(taal, reverse("orders:dashboard"))
            with self.subTest(taal=taal):
                # Sectie Nieuw en sectie Actie: elk een tabelcel en een telefoonrij.
                self.assertEqual(html.count(f'<td class="dt-amount">{tekst}</td>'), 2)
                self.assertEqual(html.count(f'<span class="r-amount">{tekst}</span>'), 2)
        tegels = {"nl": "€ 2.257,10", "en": "€2,257.10"}
        for taal, tekst in tegels.items():
            with self.subTest(taal=taal, tegel="omzet"):
                self.assertIn(
                    f'<span class="cb-tile__value">{tekst}</span>',
                    self.pagina(taal, reverse("orders:dashboard")),
                )

    def test_snelpaneel(self) -> None:
        order = self.maak_bestelling(total=GROOT)
        for taal, tekst in TEKST.items():
            html = self.pagina(taal, reverse("orders:order_quickview", args=[order.pk]))
            with self.subTest(taal=taal):
                self.assertIn(f'<div class="qv-hero-amount">{tekst}</div>', html)
                self.assertIn(f"<span>{tekst}</span>", html)

    def test_zonder_boeking(self) -> None:
        groep = {
            "title": "Betaald, maar niet geboekt",
            "count": 1,
            "total": GROOT,
            "hint": "",
            "rows": [
                {
                    "url": "/orders/1/",
                    "label": "B-1",
                    "who": "Proefklant",
                    "date": date(2026, 12, 3),
                    "amount": GROOT,
                }
            ],
        }
        with patch("orders.views.accounting_home_list.home_groups", return_value=[groep]):
            for taal, tekst in TEKST.items():
                html = self.pagina(taal, reverse("orders:accounting_home_list"))
                with self.subTest(taal=taal):
                    self.assertIn(f"(1, {tekst})</h2>", html)
                    self.assertIn(f"<td>{tekst}</td>", html)
