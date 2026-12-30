"""Geld op een geannuleerde bestelling geeft een alert, faalveilig (koude blik should-punten)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.paid_on_cancel import alert_if_money_on_cancelled
from payments.models import Payment, Refund


class AlertIfMoneyOnCancelledTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("20.00"),
            payment_method="mollie",
            status="cancelled",
        )

    def _paid(self, amount: str) -> Payment:
        return Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_mod",
            amount=Decimal(amount),
            status="paid",
            purpose=Payment.PURPOSE_MODIFICATION,
        )

    def test_geen_geld_geen_alert(self) -> None:
        self.assertFalse(alert_if_money_on_cancelled(self.order))

    def test_netto_geld_geeft_alert(self) -> None:
        self._paid("8.00")
        self.assertTrue(alert_if_money_on_cancelled(self.order))

    def test_teruggestort_telt_niet(self) -> None:
        payment = self._paid("8.00")
        Refund.objects.create(payment=payment, amount=Decimal("8.00"), status="refunded")
        self.assertFalse(alert_if_money_on_cancelled(self.order))

    def test_fout_wordt_gelogd_niet_gegooid(self) -> None:
        self._paid("8.00")
        with (
            patch(
                "alerts.services.AlertService.create_payment_without_activation_alert",
                side_effect=RuntimeError("boem"),
            ),
            self.assertLogs("orders.services.paid_on_cancel", level="ERROR"),
        ):
            self.assertFalse(alert_if_money_on_cancelled(self.order))
