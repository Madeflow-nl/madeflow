"""Tests: de dagomzet volgt een regelwijziging, ook buiten de kassa."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone

from core.models.audit_log import ActorType
from core.test_base import MadeFlowTestCase
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.order_edit import OrderEditService
from orders.services.order_edit_revenue import line_deltas, revenue_follows_lines
from products.models import Product, ProductPrice


class BookedOrderTestCase(MadeFlowTestCase):
    """Vooruitbetaalde afhaalbestelling van vandaag: 2 broden van 5,45 incl. (5,00 excl.)."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag, daily_capacity=100
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.45")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            fulfilment_type="pickup",
            payment_method="mollie",
            total=Decimal("10.90"),
            total_tax=Decimal("0.90"),
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            unit_price_incl=Decimal("5.45"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )

    def _book(self, synced: bool = True) -> DailyRevenue:
        generate_daily_revenue(self.tenant, timezone.localdate())
        row = DailyRevenue.objects.get(tenant=self.tenant, is_correction=False)
        if synced:
            row.mark_synced("ext-1")
        self.order.refresh_from_db()
        return row

    def _corrections(self) -> Any:
        return DailyRevenue.objects.filter(tenant=self.tenant, is_correction=True)

    def _lower_to_one(self) -> None:
        with revenue_follows_lines(self.order):
            OrderEditService().update_order_lines(
                self.order,
                [{"line_id": self.line.pk, "quantity": 1, "price": Decimal("5.45")}],
                actor_user=self.user,
                actor_type=ActorType.STAFF,
            )


class RevenueFollowsLinesTests(BookedOrderTestCase):
    def test_verlaging_na_het_boeken_geeft_een_min_correctie(self) -> None:
        self._book()
        self._lower_to_one()
        correction = self._corrections().get()
        self.assertEqual(correction.correction_order, self.order)
        self.assertEqual(correction.total_excl_vat, Decimal("-5.00"))
        self.assertEqual(correction.total_incl_vat, Decimal("-5.45"))

    def test_verlaging_voor_het_boeken_herberekent_de_dagomzet(self) -> None:
        row = self._book(synced=False)
        self._lower_to_one()
        self.assertFalse(self._corrections().exists())
        row.refresh_from_db()
        self.assertEqual(row.total_excl_vat, Decimal("5.00"))

    def test_bestelling_buiten_een_dagomzet_blijft_ongemoeid(self) -> None:
        self._lower_to_one()
        self.assertFalse(DailyRevenue.objects.filter(tenant=self.tenant).exists())

    def test_zelfde_aantal_geeft_geen_correctie(self) -> None:
        self._book()
        with revenue_follows_lines(self.order):
            OrderEditService().update_order_lines(
                self.order, [{"line_id": self.line.pk, "quantity": 2, "price": Decimal("5.45")}]
            )
        self.assertFalse(self._corrections().exists())

    def test_mislukte_wijziging_boekt_niets(self) -> None:
        self._book()
        with self.assertRaises(ValueError), revenue_follows_lines(self.order):
            OrderLine.objects.filter(pk=self.line.pk).update(
                quantity=1, total_price=Decimal("5.00"), total_tax=Decimal("0.45")
            )
            raise ValueError("halverwege mislukt")
        self.assertFalse(self._corrections().exists())
        self.line.refresh_from_db()
        self.assertEqual(self.line.quantity, 2)


class LineDeltasTests(BookedOrderTestCase):
    def test_verlaagd_verwijderd_en_nieuw(self) -> None:
        tweede = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("5.00"),
            unit_price_incl=Decimal("5.45"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
            tax_rate=Decimal("0.0900"),
        )
        before = list(OrderLine.objects.filter(order=self.order))
        OrderLine.objects.filter(pk=self.line.pk).update(
            quantity=1, total_price=Decimal("5.00"), total_tax=Decimal("0.45")
        )
        tweede.delete()
        nieuw = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("5.00"),
            unit_price_incl=Decimal("5.45"),
            total_price=Decimal("15.00"),
            total_tax=Decimal("1.35"),
            tax_rate=Decimal("0.0900"),
        )
        deltas = line_deltas(before, self.order)
        self.assertEqual(
            sorted((d.quantity, d.total_price, d.total_tax) for d in deltas),
            [
                (-1, Decimal("-5.00"), Decimal("-0.45")),
                (-1, Decimal("-5.00"), Decimal("-0.45")),
                (3, Decimal("15.00"), Decimal("1.35")),
            ],
        )
        self.assertIn(nieuw.pk, [d.pk for d in deltas])

    def test_vrije_regel_houdt_zijn_grootboek_in_het_verschil(self) -> None:
        """Zonder grootboek landt de correctie van een vrije regel op "Overig" (0000)."""
        vrij = OrderLine.objects.create(
            order=self.order,
            quantity=2,
            unit_price=Decimal("1.00"),
            unit_price_incl=Decimal("1.09"),
            total_price=Decimal("2.00"),
            total_tax=Decimal("0.18"),
            tax_rate=Decimal("0.0900"),
            line_description="Statiegeld",
            ledger_category="8999",
        )
        before = list(OrderLine.objects.filter(order=self.order))
        OrderLine.objects.filter(pk=vrij.pk).update(
            quantity=1, total_price=Decimal("1.00"), total_tax=Decimal("0.09")
        )
        (verlaagd,) = line_deltas(before, self.order)
        self.assertEqual(
            (verlaagd.ledger_category, verlaagd.line_description), ("8999", "Statiegeld")
        )
        vrij.delete()
        (verwijderd,) = line_deltas(before, self.order)
        self.assertEqual((verwijderd.ledger_category, verwijderd.quantity), ("8999", -2))

    def test_niets_gewijzigd_geeft_niets(self) -> None:
        self.assertEqual(
            line_deltas(list(OrderLine.objects.filter(order=self.order)), self.order), []
        )


class BackofficeLowersBookedOrderTests(BookedOrderTestCase):
    """Het gat van 17 november: verlagen in de backoffice liet de geboekte omzet staan."""

    def test_wijzigscherm_van_de_backoffice_corrigeert_de_geboekte_dagomzet(self) -> None:
        self._book()
        response = self.client.post(
            reverse("orders:api_update_lines", args=[self.order.pk]),
            data=json.dumps({"updates": [{"line_id": self.line.pk, "quantity": 1, "price": 5.45}]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self._corrections().get().total_incl_vat, Decimal("-5.45"))
        geboekt = sum(row.total_incl_vat for row in DailyRevenue.objects.filter(tenant=self.tenant))
        self.assertEqual(geboekt, Decimal("5.45"))
