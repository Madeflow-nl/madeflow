"""Backoffice-partials tonen bedragen boven 999 euro via het filter `bedrag` (NL-13c)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

GROOT = Decimal("1128.55")
TEKST = {"nl": "€ 1.128,55", "en": "€1,128.55"}


def _deel(naam: str, taal: str, **context: Any) -> str:
    with translation.override(taal):
        return " ".join(render_to_string(naam, context).split())


class BedragInBackofficePartialsTests(SimpleTestCase):
    def test_klant_kop_en_klantgroep(self) -> None:
        klant = SimpleNamespace(
            pk=1,
            name="Proefklant",
            price_category=SimpleNamespace(
                name="Horeca", free_shipping_threshold=GROOT, minimum_order_amount=GROOT
            ),
        )
        stats = SimpleNamespace(
            total_orders=3, total_value=GROOT, outstanding_amount=GROOT, overdue_invoice_count=0
        )
        for taal, tekst in TEKST.items():
            with self.subTest(taal=taal):
                kop = _deel(
                    "customers/_partials/_hero.html", taal, customer=klant, lifetime_stats=stats
                )
                self.assertEqual(kop.count(f'<div class="val">{tekst}</div>'), 2)
                groep = _deel("customers/_partials/_klantgroep.html", taal, customer=klant)
                self.assertEqual(groep.count(tekst), 2)

    def test_herhaling_klaarstaande_bestelling(self) -> None:
        order = SimpleNamespace(
            pk=1, order_number="B-1", total=GROOT, lines=SimpleNamespace(all=[1, 2])
        )
        overzicht = SimpleNamespace(
            klaarstaand=[SimpleNamespace(datum=date(2026, 12, 3), order=order, aantal_eenmalig=0)],
            uitzonderingen=[],
        )
        for taal, tekst in TEKST.items():
            with self.subTest(taal=taal):
                html = _deel(
                    "recurring_orders/partials/_quickview_leveringen.html",
                    taal,
                    overzicht=overzicht,
                )
                self.assertIn(f'<span class="qv-product-price">{tekst}</span>', html)

    def test_instellingen_boekhouding_dag_zonder_boeking(self) -> None:
        kaart = SimpleNamespace(
            complete=True,
            provider_label="Exact",
            division_name="Proef",
            division_code="1",
            gap_count=1,
            gap_listed=[SimpleNamespace(day=date(2026, 12, 3), amount=GROOT, location="")],
            gap_more=0,
        )
        # In een lopende zin: harde spatie, het bedrag breekt niet af (`bedrag_heel`).
        verwacht = {"nl": "Dagomzet van 3 december, € 1.128,55", "en": "€1,128.55"}
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = render_to_string(
                    "settings/_tab_boekhouding_inrichtkaart.html", {"setup_card": kaart}
                )
                self.assertIn(tekst, html)
