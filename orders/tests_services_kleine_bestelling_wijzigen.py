"""Klant wijzigt een bestelling: verzendregels beheert de server.

Twee dingen in één pad (docs/features/kleine-bestelling-toeslag.md):
- bug: de klant kon de bezorgkostenregel weghalen of ophogen via de wijzigpagina;
- de toeslag kleine bestelling rekent bij een wijziging opnieuw.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from orders.models import Order
from orders.services.customer_line_pricing import price_customer_lines
from orders.services.kleine_bestelling import (
    herreken_toeslag,
    normaliseer_klantregels,
    toeslag_prijs_excl,
)
from orders.tests_services_kleine_bestelling import _ToeslagBase
from payments.services_modification import _calculate_diff, create_modification_payment
from products.services.verzendproduct import ensure_toeslagproduct

LATER = date(2026, 5, 15)


class _WijzigBase(_ToeslagBase):
    def setUp(self) -> None:
        super().setUp()
        self.account.allows_on_account = True
        self.account.save()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

    def _order(self, stuks: int) -> Order:
        return self._bestel(stuks, delivery_date=LATER)

    def _post(self, order: Order, regels: list[tuple[int, int]]) -> int:
        url = reverse("api:order-edit-update-lines", args=[order.id])
        payload = {"lines": [{"product_id": pid, "quantity": qty} for pid, qty in regels]}
        resp = self.api.post(url, data=json.dumps(payload), content_type="application/json")
        order.refresh_from_db()
        return int(resp.status_code)

    def _regels(self, order: Order) -> dict[str, int]:
        return {
            regel.product.name if regel.product else "": regel.quantity
            for regel in order.lines.select_related("product")
        }


class BezorgkostenBeschermdTests(_WijzigBase):
    """De bug: zonder toeslag-instelling, alleen de bezorgkostenregel."""

    def setUp(self) -> None:
        super().setUp()
        self.account.small_order_threshold = None
        self.account.save()

    def test_klant_laat_bezorgkosten_weg_ze_blijven_staan(self) -> None:
        order = self._order(20)
        totaal = order.total
        self.assertEqual(self._post(order, [(self.brood.pk, 20)]), 200)
        self.assertEqual(self._regels(order), {"Brood": 20, "Verzendkosten": 1})
        self.assertEqual(order.total, totaal)

    def test_klant_zet_bezorgkosten_op_drie_het_blijft_een(self) -> None:
        order = self._order(20)
        totaal = order.total
        self._post(order, [(self.brood.pk, 20), (self.bezorgen.pk, 3)])
        self.assertEqual(self._regels(order)["Verzendkosten"], 1)
        self.assertEqual(order.total, totaal)

    def test_gewone_wijziging_werkt_nog(self) -> None:
        order = self._order(20)
        self._post(order, [(self.brood.pk, 22), (self.bezorgen.pk, 1)])
        self.assertEqual(self._regels(order), {"Brood": 22, "Verzendkosten": 1})


class ToeslagHerrekendTests(_WijzigBase):
    def test_van_13_naar_16_toeslag_vervalt(self) -> None:
        order = self._order(13)
        self.assertIn("Toeslag kleine bestelling", self._regels(order))
        totaal = order.total
        self._post(order, [(self.brood.pk, 16), (self.bezorgen.pk, 1)])
        self.assertNotIn("Toeslag kleine bestelling", self._regels(order))
        self.assertEqual(order.total, totaal + Decimal("9.00") - Decimal("5.00"))

    def test_van_16_naar_13_toeslag_komt_erbij(self) -> None:
        order = self._order(16)
        totaal = order.total
        self._post(order, [(self.brood.pk, 13), (self.bezorgen.pk, 1)])
        self.assertEqual(self._regels(order)["Toeslag kleine bestelling"], 1)
        self.assertEqual(order.total, totaal - Decimal("9.00") + Decimal("5.00"))

    def test_klant_poetst_de_toeslag_weg_hij_komt_terug(self) -> None:
        order = self._order(13)
        totaal = order.total
        self._post(order, [(self.brood.pk, 13)])
        self.assertEqual(self._regels(order)["Toeslag kleine bestelling"], 1)
        self.assertEqual(order.total, totaal)

    def test_klant_zet_toeslag_op_vijf_het_blijft_een(self) -> None:
        order = self._order(13)
        toeslag = ensure_toeslagproduct(self.tenant)
        self._post(order, [(self.brood.pk, 13), (toeslag.pk, 5)])
        self.assertEqual(self._regels(order)["Toeslag kleine bestelling"], 1)

    def test_prijsplan_bevat_de_toeslag_zonder_korting(self) -> None:
        self.account.discount_percentage = Decimal("10")
        self.account.discount_includes_shipping = True
        self.account.save()
        order = self._order(16)
        plan = price_customer_lines(order, normaliseer_klantregels(order, [(self.brood.pk, 13)]))
        toeslag_pk = ensure_toeslagproduct(self.tenant).pk
        rij = next(r for r in plan["lines"] if r["product_id"] == toeslag_pk)
        self.assertEqual(Decimal(rij["total_price"]) + Decimal(rij["total_tax"]), Decimal("5.00"))


class WijzigpaginaTests(_WijzigBase):
    def test_verzendregels_staan_vast_op_de_pagina(self) -> None:
        order = self._order(13)
        with override_settings(ROOT_URLCONF="shop.urls"):
            resp = self.client.get(reverse("shop-order-edit", args=[order.id]))
        self.assertEqual(resp.status_code, 200)
        vast = {regel["name"]: regel["vast"] for regel in resp.context["initial_lines"]}
        self.assertEqual(
            vast, {"Brood": False, "Verzendkosten": True, "Toeslag kleine bestelling": True}
        )


class NormaliseerTests(_WijzigBase):
    def test_idempotent(self) -> None:
        order = self._order(13)
        een = normaliseer_klantregels(order, [(self.brood.pk, 13)])
        self.assertEqual(normaliseer_klantregels(order, een), een)

    def test_alle_producten_weg_geeft_geen_bestelling_met_alleen_kosten(self) -> None:
        order = self._order(13)
        self.assertEqual(normaliseer_klantregels(order, []), [])
        self.assertEqual(normaliseer_klantregels(order, [(self.bezorgen.pk, 1)]), [])

    def test_afhalen_nooit_toeslag(self) -> None:
        order = self._bestel(
            3,
            fulfilment_type="pickup",
            delivery_date=None,
            shipping_address=None,
            pickup_date=LATER,
            pickup_location=self.locatie,
        )
        self.assertEqual(normaliseer_klantregels(order, [(self.brood.pk, 3)]), [(self.brood.pk, 3)])

    def test_toeslag_prijs_zonder_instelling_faalt(self) -> None:
        self.account.small_order_fee = None
        with self.assertRaises(ValueError):
            toeslag_prijs_excl(ensure_toeslagproduct(self.tenant), self.account)


class HerrekenToeslagTests(_WijzigBase):
    """Bestaande order; de lade-paden staan in recurring_orders.tests_services_toeslag_lade."""

    def _toeslagen(self, order: Order) -> int:
        return order.lines.filter(product__shipping_kind="kleine_bestelling").count()

    def test_weggehaalde_toeslag_komt_terug_onder_de_grens(self) -> None:
        order = self._order(13)
        order.lines.filter(product__shipping_kind="kleine_bestelling").delete()
        self.assertTrue(herreken_toeslag(order))
        self.assertEqual(self._toeslagen(order), 1)

    def test_boven_de_grens_gaat_hij_eraf(self) -> None:
        order = self._order(13)
        order.lines.filter(product=self.brood).update(quantity=16)
        self.assertTrue(herreken_toeslag(order))
        self.assertEqual(self._toeslagen(order), 0)

    def test_staat_goed_dan_verandert_er_niets(self) -> None:
        order = self._order(13)
        self.assertFalse(herreken_toeslag(order))
        self.assertEqual(self._toeslagen(order), 1)


class OnlineBetaaldTests(_WijzigBase):
    """Mollie/bitcoin: de toeslag staat vast (koude blik ronde 2, bevinding 1)."""

    def _online(self, stuks: int) -> Order:
        order = self._order(stuks)
        Order.objects.filter(pk=order.pk).update(payment_method="mollie")
        order.refresh_from_db()
        return order

    def test_meer_bestellen_houdt_de_toeslag_en_kost_alleen_de_broden(self) -> None:
        order = self._online(14)
        regels = normaliseer_klantregels(order, [(self.brood.pk, 15)])
        toeslag_pk = ensure_toeslagproduct(self.tenant).pk
        self.assertIn((toeslag_pk, 1), regels)
        self.assertEqual(_calculate_diff(order, regels), Decimal("3.00"))

    def test_meer_bestellen_via_de_api_wordt_niet_geweigerd(self) -> None:
        order = self._online(14)
        totaal = order.total
        self.assertEqual(self._post(order, [(self.brood.pk, 15)]), 200)
        self.assertEqual(self._regels(order)["Toeslag kleine bestelling"], 1)
        self.assertEqual(order.total, totaal + Decimal("3.00"))

    def test_minder_bestellen_voegt_geen_toeslag_toe_en_blijft_geweigerd(self) -> None:
        order = self._online(15)
        regels = normaliseer_klantregels(order, [(self.brood.pk, 14)])
        self.assertNotIn(ensure_toeslagproduct(self.tenant).pk, [pid for pid, _ in regels])
        self.assertEqual(self._post(order, [(self.brood.pk, 14)]), 400)

    def test_herreken_doet_niets(self) -> None:
        order = self._online(15)
        self.assertFalse(herreken_toeslag(order))


class ModificatieVangnetTests(_WijzigBase):
    def test_service_normaliseert_ook_zonder_endpoint(self) -> None:
        self.account.small_order_threshold = None
        self.account.save()
        order = self._order(20)
        create_modification_payment(order, [(self.brood.pk, 18)])
        self.assertEqual(self._regels(order), {"Brood": 18, "Verzendkosten": 1})
