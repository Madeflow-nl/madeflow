"""Een regel met uitgegeven cadeaubonnen blijft staan (koude blik 2, punt 2)."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from gifts.services.order_policy import ensure_customer_lines_allowed
from orders.models import Order, OrderCreatedVia, OrderLine
from orders.services.order_edit import OrderEditNotAllowed, OrderEditService
from orders.services.order_status import OrderStatusService
from payments.models import Payment
from vouchers.models import GiftVoucher
from vouchers.services.issuance import vouchers_for_order
from vouchers.services.line_policy import (
    ensure_customer_voucher_lines_kept,
    ensure_voucher_lines_kept,
    issued_voucher_line_ids,
)
from vouchers.tests_hulp import maak_bonproduct, maak_product, zet_bonnen_aan

D = Decimal


class BonregelVastTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        self.bon = maak_bonproduct(self.tenant, self.price_category, "25.00")
        self.brood = maak_product(self.tenant, self.price_category, self.vat_laag, "5.00")
        klant = Customer.objects.create(tenant=self.tenant, name="Anne", email="anne@example.com")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=klant,
            status="pending",
            fulfilment_type="pickup",
            payment_method="mollie",
            created_via=OrderCreatedVia.WEBSHOP,
            order_date=timezone.now(),
            total=D("55.00"),
            total_tax=D("0.41"),
        )
        self.bonregel = OrderLine.objects.create(
            order=self.order,
            product=self.bon,
            quantity=2,
            unit_price=D("25.00"),
            total_price=D("50.00"),
            total_tax=D("0"),
            tax_rate=D("0"),
        )
        self.broodregel = OrderLine.objects.create(
            order=self.order,
            product=self.brood,
            quantity=1,
            unit_price=D("4.59"),
            unit_price_incl=D("5.00"),
            total_price=D("4.59"),
            total_tax=D("0.41"),
            tax_rate=D("0.09"),
        )
        Payment.objects.create(order=self.order, amount=D("55.00"), status="paid", method="ideal")
        OrderStatusService().transition(
            self.order, "processing", via="webhook", skip_auto_invoice=True, notify_customer=False
        )
        self.assertEqual(len(vouchers_for_order(self.order)), 2)

    def _updates(self, bon_aantal: int | None = 2) -> list[dict[str, object]]:
        updates: list[dict[str, object]] = [
            {"line_id": self.broodregel.pk, "quantity": 1, "price": D("5.00")}
        ]
        if bon_aantal is not None:
            updates.append(
                {"line_id": self.bonregel.pk, "quantity": bon_aantal, "price": D("25.00")}
            )
        return updates

    def test_regels_met_uitgegeven_bonnen_zijn_bekend(self) -> None:
        self.assertEqual(issued_voucher_line_ids(self.order), {self.bonregel.pk})

    def test_backoffice_mag_het_aantal_bonnen_niet_verlagen(self) -> None:
        with self.assertRaises(OrderEditNotAllowed) as ctx:
            OrderEditService().update_order_lines(self.order, self._updates(1))
        self.assertIn("cadeaubonnen uitgegeven", str(ctx.exception))
        self.assertEqual(OrderLine.objects.get(pk=self.bonregel.pk).quantity, 2)
        self.assertEqual(GiftVoucher.objects.filter(order_line=self.bonregel).count(), 2)

    def test_backoffice_mag_de_bonregel_niet_weghalen_of_de_prijs_wijzigen(self) -> None:
        for updates in (
            self._updates(None),
            [*self._updates(None), {"line_id": self.bonregel.pk, "quantity": 2, "price": D("20")}],
        ):
            with self.subTest(updates=updates), self.assertRaises(OrderEditNotAllowed):
                ensure_voucher_lines_kept(self.order, updates)

    def test_de_rest_van_de_bestelling_mag_wel_wijzigen(self) -> None:
        updates = self._updates(2)
        updates[0]["quantity"] = 3
        ensure_voucher_lines_kept(self.order, updates)

    def test_klant_mag_het_aantal_bonnen_niet_verlagen(self) -> None:
        with self.assertRaises(OrderEditNotAllowed):
            ensure_customer_voucher_lines_kept(self.order, [(self.bon.pk, 1), (self.brood.pk, 5)])
        with self.assertRaises(OrderEditNotAllowed):
            ensure_customer_lines_allowed(self.order, iter([(self.bon.pk, 1), (self.brood.pk, 5)]))
        ensure_customer_voucher_lines_kept(self.order, [(self.bon.pk, 2), (self.brood.pk, 5)])

    def test_bon_die_nog_niet_betaald_is_mag_wel_gewijzigd_worden(self) -> None:
        GiftVoucher.objects.filter(order_line=self.bonregel).update(order_line=None)
        ensure_voucher_lines_kept(self.order, self._updates(1))
