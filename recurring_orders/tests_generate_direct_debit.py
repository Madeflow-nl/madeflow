"""Generator-vertaling voor automatische incasso (PLAN_HERHALING_INCASSO COMMIT_2).

Een herhaling met betaalwijze `direct_debit` levert cron-orders op met
`payment_method="on_account"`: het geld loopt via de maandfactuur, dus de order
volgt het gewone factuurspoor en gaat direct naar `processing`.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule
from recurring_orders.services import create_schedule, generate_due_order
from recurring_orders.services.generate import _order_payment_method_for


class OrderPaymentMethodForTemplateTests(MadeFlowTestCase):
    """De vertaaltabel zelf, los van de generator."""

    def _template(self, payment_method: str) -> MagicMock:
        template = MagicMock()
        template.payment_method = payment_method
        return template

    def test_direct_debit_wordt_op_rekening(self) -> None:
        """De machtiging hangt aan de klant; de order volgt het factuurspoor."""
        self.assertEqual(_order_payment_method_for(self._template("direct_debit")), "on_account")

    def test_op_rekening_blijft_op_rekening(self) -> None:
        self.assertEqual(_order_payment_method_for(self._template("on_account")), "on_account")

    def test_mollie_blijft_mollie(self) -> None:
        """Bestaand gedrag, niet repareren in deze commit."""
        self.assertEqual(_order_payment_method_for(self._template("mollie")), "mollie")

    def test_lege_betaalwijze_valt_terug_op_rekening(self) -> None:
        self.assertEqual(_order_payment_method_for(self._template("")), "on_account")


class GenerateDueOrderDirectDebitTests(MadeFlowTestCase):
    """De cron-order van een incasso-herhaling is een op-rekening-order."""

    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            address="Teststraat 1, 1234 AB Teststad",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("5.00"),
        )
        self.template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=self.template_order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )

    def _schedule_met_betaalwijze(self, payment_method: str) -> OrderSchedule:
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=timezone.localdate(),
            created_by_tenant=True,
        )
        schedule.refresh_from_db()
        assert schedule.template is not None
        schedule.template.payment_method = payment_method
        schedule.template.save(update_fields=["payment_method"])
        return schedule

    @patch("recurring_orders.services.generate.enqueue")
    def test_incasso_levert_op_rekening_order_in_processing(self, mock_enqueue: MagicMock) -> None:
        schedule = self._schedule_met_betaalwijze("direct_debit")

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        order.refresh_from_db()
        self.assertEqual(order.payment_method, "on_account")
        self.assertEqual(order.status, "processing")

    @patch("recurring_orders.services.generate.enqueue")
    def test_incasso_order_komt_nooit_als_mollie_binnen(self, mock_enqueue: MagicMock) -> None:
        """Misbruikscenario: een `mollie`-order zou onbetaalbaar pending blijven staan."""
        schedule = self._schedule_met_betaalwijze("direct_debit")

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        self.assertNotEqual(order.payment_method, "mollie")
        self.assertNotEqual(order.status, "pending")

    @patch("recurring_orders.services.generate.enqueue")
    def test_op_rekening_herhaling_ongewijzigd(self, mock_enqueue: MagicMock) -> None:
        schedule = self._schedule_met_betaalwijze("on_account")

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(order.payment_method, "on_account")
