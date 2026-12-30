"""Tests voor het cron-vangnet dat verlaten kassa-pin-counter-orders opruimt (C2).

Een counter-order die ``start_pin_sale`` vóór de betaling aanmaakte en die nooit rond
kwam (kassier hielp de volgende klant) blijft anders eeuwig op ``pending`` hangen. De
opschoning annuleert alleen oude, onbetaalde kassa-counter-orders; recente of betaalde
orders blijven ongemoeid.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderCreatedVia
from payments.models import Payment
from payments.services_terminal import POS_METHOD

_CMD = "opschonen_verlaten_pin_orders"


class OpschonenVerlatenPinOrdersTests(FrozenTimeMixin, MadeFlowTestCase):
    """De opschoning annuleert verlaten pin-counter-orders, maar niets legitiems."""

    def _counter_order(self, *, minutes_old: int, status: str = "pending") -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method="mollie",
            fulfilment_type="counter",
            created_via=OrderCreatedVia.KASSA,
            order_date=timezone.now(),
            total=Decimal("6.00"),
        )
        # created_at is auto_now_add; via update() overschrijven voor de leeftijdstest.
        old = timezone.now() - timedelta(minutes=minutes_old)
        Order.objects.filter(pk=order.pk).update(created_at=old)
        return order

    def _run(self) -> str:
        out = StringIO()
        call_command(_CMD, stdout=out)
        return out.getvalue()

    def _run_dry(self) -> str:
        out = StringIO()
        call_command(_CMD, "--dry-run", stdout=out)
        return out.getvalue()

    def test_verlaten_pin_order_geannuleerd_en_pos_opgeruimd(self) -> None:
        """Oud + pending + geen paid payment -> cancelled; de verweesde POS ook opgeruimd."""
        order = self._counter_order(minutes_old=200)
        pos = Payment.objects.create(
            order=order, method=POS_METHOD, amount=Decimal("6.00"), status="pending"
        )

        self._run()

        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        pos.refresh_from_db()
        self.assertEqual(pos.status, "cancelled")  # C1-opruiming via OrderCancelService

    def test_order_met_niet_bevestigde_pin_blijft_staan(self) -> None:
        """Alleen de eigenaar sluit een niet bevestigde pin af; de opruimer blijft eraf."""
        order = self._counter_order(minutes_old=600)
        pos = Payment.objects.create(
            order=order,
            method=POS_METHOD,
            amount=Decimal("6.00"),
            status="pending",
            pos_needs_human_at=timezone.now() - timedelta(hours=9),
        )

        uitvoer = self._run()

        order.refresh_from_db()
        pos.refresh_from_db()
        self.assertEqual((order.status, pos.status), ("pending", "pending"))
        self.assertNotIn(order.order_number, uitvoer)
        self.assertNotIn(order.order_number, self._run_dry())

    def test_afgeschreven_niet_bevestigde_pin_houdt_de_opruimer_niet_tegen(self) -> None:
        """Het slot volgt de lopende betaling: is die afgesloten, dan ruimt de taak gewoon op."""
        order = self._counter_order(minutes_old=600)
        Payment.objects.create(
            order=order,
            method=POS_METHOD,
            amount=Decimal("6.00"),
            status="failed",
            pos_needs_human_at=timezone.now() - timedelta(hours=9),
        )
        Payment.objects.create(
            order=order, method=POS_METHOD, amount=Decimal("6.00"), status="pending"
        )

        self._run()

        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")

    def test_recente_order_blijft_pending(self) -> None:
        """Een net aangemaakte order (betaling mogelijk onderweg) mag NIET gecanceld."""
        order = self._counter_order(minutes_old=10)

        self._run()

        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_order_met_paid_payment_ongemoeid(self) -> None:
        """Misbruik-guard: een order met een betaalde Payment wordt nooit gecanceld."""
        order = self._counter_order(minutes_old=200)
        Payment.objects.create(
            order=order,
            method=POS_METHOD,
            amount=Decimal("6.00"),
            status="paid",
            paid_at=timezone.now(),
        )

        self._run()

        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_niet_kassa_counter_order_ongemoeid(self) -> None:
        """Alleen kassa-counter-orders vallen onder de opschoning (geen webshop-order)."""
        order = self._counter_order(minutes_old=200)
        Order.objects.filter(pk=order.pk).update(
            fulfilment_type="pickup", created_via=OrderCreatedVia.WEBSHOP
        )

        self._run()

        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_dry_run_annuleert_niet(self) -> None:
        order = self._counter_order(minutes_old=200)

        out = StringIO()
        call_command(_CMD, "--dry-run", stdout=out)

        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
        self.assertIn("DRY RUN", out.getvalue())
