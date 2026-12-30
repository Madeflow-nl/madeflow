"""Bakherinnering uitzetten per bakkerij en per product (workshop).

Laag 1 is de queryset-filter in ``send_baking_reminders``; laag 2 is
``order_wants_baking_reminder`` in ``send_baking_reminder``, die ook een resend
of shell-aanroep tegenhoudt.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from notifications.services.preferences import (
    order_wants_baking_reminder,
    send_baking_reminder,
)
from notifications.tests_services_preferences import _OrderFixtureBase
from orders.models import Order, OrderLine
from products.models import Product


class _UitzettenBase(FrozenTimeMixin, _OrderFixtureBase):
    def setUp(self) -> None:
        super().setUp()
        self.workshop = Product.objects.create(
            tenant=self.tenant,
            name="Workshop desembrood",
            sku="WORK-PREF",
            is_active=True,
            baking_reminder_enabled=False,
        )
        self.tomorrow = (timezone.now() + timedelta(days=1)).date()

    def _workshop_order(self) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date=self.tomorrow,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("495.00"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=order,
            product=self.workshop,
            quantity=1,
            unit_price=Decimal("495.00"),
            total_price=Decimal("495.00"),
        )
        return order

    def _run(self) -> None:
        call_command("send_baking_reminders", stdout=StringIO())


class ProductUitTests(_UitzettenBase):
    def test_alleen_workshop_geen_herinnering(self) -> None:
        order = self._workshop_order()
        self._run()
        self.assertEqual(len(mail.outbox), 0)
        order.refresh_from_db()
        self.assertIsNone(order.baking_reminder_sent_at)

    def test_workshop_met_brood_wel_herinnering(self) -> None:
        order = self._workshop_order()
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("2.50"),
            total_price=Decimal("5.00"),
        )
        self._run()
        self.assertEqual(len(mail.outbox), 1)

    def test_vrije_regel_telt_als_bakken(self) -> None:
        order = self._workshop_order()
        OrderLine.objects.create(
            order=order,
            product=None,
            line_description="Taart op maat",
            quantity=1,
            unit_price=Decimal("30.00"),
            total_price=Decimal("30.00"),
        )
        self.assertTrue(order_wants_baking_reminder(order))

    def test_order_zonder_regels_houdt_herinnering(self) -> None:
        """Alleen een order met een uitgezet product verandert van gedrag."""
        order = self._make_order(pickup_date=self.tomorrow)
        order.lines.all().delete()
        self.assertTrue(order_wants_baking_reminder(order))
        self._run()
        self.assertEqual(len(mail.outbox), 1)

    def test_service_weigert_workshop_order_ook_buiten_command(self) -> None:
        """Laag 2: een directe aanroep (resend, shell) gaat ook niet door."""
        self.assertFalse(send_baking_reminder(self._workshop_order()))
        self.assertEqual(len(mail.outbox), 0)


class BakkerijUitTests(_UitzettenBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.baking_reminder_enabled = False
        self.tenant.save(update_fields=["baking_reminder_enabled"])

    def test_command_slaat_bakkerij_over(self) -> None:
        order = self._make_order(pickup_date=self.tomorrow)
        self._run()
        self.assertEqual(len(mail.outbox), 0)
        order.refresh_from_db()
        self.assertIsNone(order.baking_reminder_sent_at)

    def test_service_weigert_bij_bakkerij_uit(self) -> None:
        order = self._make_order(pickup_date=self.tomorrow)
        self.assertFalse(send_baking_reminder(order))
        self.assertEqual(len(mail.outbox), 0)

    def test_andere_bakkerij_blijft_aan(self) -> None:
        """Default staat aan: de standaard-order van een gewone bakkerij gaat door."""
        self.tenant.baking_reminder_enabled = True
        self.tenant.save(update_fields=["baking_reminder_enabled"])
        self._make_order(pickup_date=self.tomorrow)
        self._run()
        self.assertEqual(len(mail.outbox), 1)
