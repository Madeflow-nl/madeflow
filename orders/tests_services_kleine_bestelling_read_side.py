"""Toeslag kleine bestelling in overzicht, factuur, pakbon en mail.

Zie docs/features/kleine-bestelling-toeslag.md.
"""

from __future__ import annotations

from decimal import Decimal

from notifications.context._helpers import _build_order_lines
from orders.packing_slip_context import shipping_label, split_shipping_lines
from orders.services.accounting_lines import ledger_category_for_line
from orders.services.invoice_service import _build_line_items_snapshot
from orders.services.kleine_bestelling import toeslag_regel_schatting
from orders.tests_services_kleine_bestelling import _ToeslagBase
from recurring_orders.services.mandate_overview import (
    build_order_overview,
    build_schedule_overview,
)
from recurring_orders.tests_services_generate_bezorging import _BezorgAfspraakBase


class ToeslagFactuurEnPakbonTests(_ToeslagBase):
    def test_factuur_eigen_regel_met_naam_bezorgkosten_apart(self) -> None:
        order = self._bestel(13)
        items = {i["product_name"]: i for i in _build_line_items_snapshot([order])}
        self.assertFalse(items["Toeslag kleine bestelling"]["is_shipping"])
        self.assertTrue(items["Verzendkosten"]["is_shipping"])

    def test_grootboek_blijft_verzendkosten(self) -> None:
        order = self._bestel(13)
        regel = order.lines.get(product__shipping_kind="kleine_bestelling")
        bezorg = order.lines.get(product=self.bezorgen)
        self.assertEqual(ledger_category_for_line(regel), ledger_category_for_line(bezorg))

    def test_pakbon_niet_tussen_de_producten_en_eigen_naam(self) -> None:
        order = self._bestel(13)
        producten, verzend = split_shipping_lines(list(order.lines.select_related("product")))
        self.assertEqual([r.product.name for r in producten if r.product], ["Brood"])
        labels = sorted(shipping_label(r) for r in verzend)
        self.assertEqual(labels, ["Toeslag kleine bestelling", "Verzendkosten"])

    def test_bevestigingsmail_noemt_de_toeslag(self) -> None:
        order = self._bestel(13)
        namen = [regel["product_name"] for regel in _build_order_lines(order)]
        self.assertIn("Toeslag kleine bestelling", namen)

    def test_order_overzicht_telt_de_toeslag_een_keer(self) -> None:
        order = self._bestel(13)
        overzicht = build_order_overview(order, self.customer)
        namen = [regel.product_name for regel in overzicht.lines]
        self.assertEqual(namen.count("Toeslag kleine bestelling"), 1)

    def test_schatting_excl_voor_zakelijke_weergave(self) -> None:
        schatting = toeslag_regel_schatting(self.account, 13, incl_vat=False)
        self.assertEqual(schatting, ("Toeslag kleine bestelling", Decimal("4.59")))
        self.assertIsNone(toeslag_regel_schatting(self.account, 15, incl_vat=True))


class ToeslagVasteBestellingOverzichtTests(_BezorgAfspraakBase):
    def test_overzicht_toont_dezelfde_toeslag_als_de_generator(self) -> None:
        account = self.customer.customeraccount
        account.small_order_threshold = 15
        account.small_order_fee = Decimal("5.00")
        account.save()
        overzicht = build_schedule_overview(self._afspraak_met_eigen_adres(), self.customer)
        regels = {regel.product_name: regel.amount for regel in overzicht.lines}
        self.assertEqual(regels["Toeslag kleine bestelling"], Decimal("5.00"))

    def test_zonder_instelling_geen_toeslag_in_overzicht(self) -> None:
        overzicht = build_schedule_overview(self._afspraak_met_eigen_adres(), self.customer)
        self.assertNotIn("Toeslag kleine bestelling", [r.product_name for r in overzicht.lines])
