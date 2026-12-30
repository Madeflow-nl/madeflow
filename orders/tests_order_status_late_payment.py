"""Tests voor de late-betaling-activering (failed -> processing).

Afgesplitst van ``tests_order_status.py`` (size-backstop). Prod-aanleiding:
KRS-2026-0478 (EUR 12,00 iDEAL binnengekomen op een order die al op ``failed``
stond; geen mail, geen omzetboeking, alleen een warning in de logs).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from orders.models import DailyRevenue, Order, OrderLine
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from orders.tests_order_status import OrderStatusServiceTestBase
from payments.models import Payment
from products.models import Product, VatCategory


class LatePaymentActivationTests(OrderStatusServiceTestBase):
    """failed -> processing: de klant betaalt alsnog na een verlopen poging.

    Prod-aanleiding: KRS-2026-0478 (EUR 12,00 iDEAL binnen, order bleef failed,
    geen mail, geen omzetboeking, alleen een warning in de logs).
    """

    def test_failed_order_with_paid_payment_activates(self) -> None:
        order = self.create_order(status="failed", payment_method="mollie")
        Payment.objects.create(
            order=order,
            mollie_payment_id="tr_late",
            status="paid",
            amount=Decimal("10.00"),
        )

        result = self.service.transition(order, "processing", via="webhook")

        self.assertEqual(result.status, "processing")

    def test_failed_order_without_payment_stays_failed(self) -> None:
        order = self.create_order(status="failed", payment_method="mollie")

        with self.assertRaises(InvalidTransitionError):
            self.service.transition(order, "processing", via="webhook")

        order.refresh_from_db()
        self.assertEqual(order.status, "failed")

    def test_cancelled_order_is_never_reactivated(self) -> None:
        order = self.create_order(status="cancelled", payment_method="mollie")
        Payment.objects.create(
            order=order,
            mollie_payment_id="tr_op_geannuleerde_order",
            status="paid",
            amount=Decimal("10.00"),
        )

        with self.assertRaises(InvalidTransitionError):
            self.service.transition(order, "processing", via="webhook")

        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")

    def test_activation_sends_confirmation_email(self) -> None:
        order = self.create_order(status="failed", payment_method="mollie")
        Payment.objects.create(
            order=order,
            mollie_payment_id="tr_late_mail",
            status="paid",
            amount=Decimal("10.00"),
        )

        with patch.object(OrderStatusService, "_send_processing_emails") as mock_mail:
            self.service.transition(order, "processing", via="webhook")

        mock_mail.assert_called_once()


class LateRevenueCatchupTests(OrderStatusServiceTestBase):
    """Een alsnog geactiveerde order landt in de dagomzet van zijn eigen dag."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=VatCategory.objects.filter(tenant=self.tenant, slug="laag").first(),
        )

    def _paid_failed_order(self, days_ago: int) -> Order:
        """Mollie-order met een echte regel (zonder regels boekt de dagomzet niets)."""
        order = self.create_order(status="failed", payment_method="mollie")
        Order.objects.filter(pk=order.pk).update(
            order_date=timezone.now() - timedelta(days=days_ago)
        )
        order.refresh_from_db()
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        Payment.objects.create(
            order=order,
            mollie_payment_id=f"tr_catchup_{days_ago}",
            status="paid",
            amount=Decimal("10.00"),
        )
        return order

    def test_order_from_a_past_day_is_booked_after_activation(self) -> None:
        order = self._paid_failed_order(days_ago=3)
        boekdag = timezone.localtime(order.order_date).date()

        self.service.transition(order, "processing", via="webhook")

        order.refresh_from_db()
        self.assertIsNotNone(order.daily_revenue)
        assert order.daily_revenue is not None
        self.assertEqual(order.daily_revenue.date, boekdag)

    def test_order_from_today_is_left_to_the_nightly_run(self) -> None:
        order = self._paid_failed_order(days_ago=0)

        self.service.transition(order, "processing", via="webhook")

        order.refresh_from_db()
        self.assertIsNone(order.daily_revenue)
        self.assertFalse(DailyRevenue.objects.filter(tenant=self.tenant).exists())

    def test_catchup_failure_does_not_break_the_transition(self) -> None:
        order = self._paid_failed_order(days_ago=2)

        with patch(
            "orders.services.daily_revenue.generate_daily_revenue",
            side_effect=RuntimeError("boem"),
        ):
            result = self.service.transition(order, "processing", via="webhook")

        self.assertEqual(result.status, "processing")
