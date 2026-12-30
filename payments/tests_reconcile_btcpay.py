"""Tests voor het reconciliatie-vangnet ``reconcile_btcpay_invoices`` (COMMIT_6).

Het command hergebruikt het webhook-settle-pad (``process_btcpay_invoice``):
hier testen we de selectie (alleen oude pending bitcoin-payments), het
overslaan van kapotte tenants (fail-safe per item) en de cancelled-order-rand.
FrozenTimeMixin: de min-age-cutoff rekent met de klok.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, PickupLocation
from payments.models import Payment, TenantPaymentSettings

_GET_INVOICE = "payments.services_btcpay.BtcpayService.get_invoice"


class _ReconcileTestBase(FrozenTimeMixin, TwoTenantTestCase):
    """Geconfigureerde tenant + oude pending bitcoin-payment."""

    def setUp(self) -> None:
        super().setUp()
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel BTC", type="shop", is_active=True
        )

    def _order(self, tenant: Tenant | None = None, status: str = "pending") -> Order:
        tenant = tenant or self.tenant
        customer = self.customer if tenant == self.tenant else self.other_customer
        location = self.location
        if tenant != self.tenant:
            location = PickupLocation.objects.create(
                tenant=tenant, name="Winkel B", type="shop", is_active=True
            )
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            status=status,
            payment_method="bitcoin",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            pickup_date=date(2026, 8, 1),
            pickup_location=location,
        )

    def _payment(
        self, order: Order, invoice_id: str, *, age_hours: int = 1, status: str = "pending"
    ) -> Payment:
        payment = Payment.objects.create(
            order=order,
            amount=Decimal("12.50"),
            status=status,
            method="bitcoin",
            btcpay_invoice_id=invoice_id,
        )
        # created_at is auto_now_add; backdaten zodat de min-age-cutoff matcht.
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(hours=age_hours)
        )
        payment.refresh_from_db()
        return payment

    def _run(self, **options: Any) -> str:
        out = StringIO()
        call_command("reconcile_btcpay_invoices", stdout=out, **options)
        return out.getvalue()


class ReconcileBtcpaySettleTests(_ReconcileTestBase):
    """Gemiste webhook wordt via het gedeelde settle-pad ingelopen."""

    @patch(_GET_INVOICE)
    def test_missed_webhook_settles_order(self, mock_get: MagicMock) -> None:
        order = self._order()
        payment = self._payment(order, "inv_missed")
        mock_get.return_value = {"id": "inv_missed", "status": "Settled"}

        out = self._run()

        payment.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(payment.status, "paid")
        self.assertEqual(order.status, "processing")
        self.assertIn("1 verwerkt", out)

    @patch(_GET_INVOICE)
    def test_terminal_payment_untouched(self, mock_get: MagicMock) -> None:
        """Al-terminale payments vallen buiten de selectie (idempotent)."""
        order = self._order(status="processing")
        self._payment(order, "inv_paid", status="paid")

        self._run()

        mock_get.assert_not_called()

    @patch(_GET_INVOICE)
    def test_fresh_payment_waits_for_webhook(self, mock_get: MagicMock) -> None:
        """Een verse invoice (< min-age) krijgt eerst de webhook-kans."""
        order = self._order()
        payment = self._payment(order, "inv_fresh", age_hours=0)

        self._run()

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
        mock_get.assert_not_called()

    @patch(_GET_INVOICE)
    def test_cancelled_order_not_reopened_but_logged(self, mock_get: MagicMock) -> None:
        """Reconciliatie op een geannuleerde order: geen settle van de order, wel log."""
        order = self._order(status="cancelled")
        payment = self._payment(order, "inv_cancelled")
        mock_get.return_value = {"id": "inv_cancelled", "status": "Settled"}

        with self.assertLogs("payments.services_btcpay", level="ERROR") as logs:
            self._run()

        payment.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(payment.status, "paid")  # geld blijft traceerbaar
        self.assertEqual(order.status, "cancelled")
        self.assertTrue(any("order_paid_after_cancellation" in line for line in logs.output))


class ReconcileBtcpayFailSafeTests(_ReconcileTestBase):
    """Per-item fail-safe: een kapotte tenant blokkeert de rest niet."""

    @patch(_GET_INVOICE)
    def test_tenant_without_config_skipped_others_processed(self, mock_get: MagicMock) -> None:
        # Tenant B: bitcoin-payment maar koppeling inmiddels verwijderd.
        order_b = self._order(tenant=self.other_tenant)
        payment_b = self._payment(order_b, "inv_no_config")
        # Tenant A (geconfigureerd): moet gewoon verwerkt worden.
        order_a = self._order()
        payment_a = self._payment(order_a, "inv_ok")
        mock_get.return_value = {"id": "inv_ok", "status": "Settled"}

        out = self._run()

        payment_a.refresh_from_db()
        payment_b.refresh_from_db()
        self.assertEqual(payment_a.status, "paid")
        self.assertEqual(payment_b.status, "pending")
        self.assertIn("1 verwerkt", out)
        self.assertIn("1 overgeslagen", out)

    @patch(_GET_INVOICE)
    def test_unreachable_node_skips_without_crash(self, mock_get: MagicMock) -> None:
        from payments.services_btcpay import BtcpayError

        order = self._order()
        payment = self._payment(order, "inv_down")
        mock_get.side_effect = BtcpayError("node down")

        out = self._run()

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
        self.assertIn("1 overgeslagen", out)


class ReconcileBtcpayNodeAlertTests(_ReconcileTestBase):
    """De cron-sweep voedt de bitcoin_node_down-alert (aan bij fail, dicht bij herstel)."""

    def setUp(self) -> None:
        super().setUp()
        # De sweep kijkt alleen naar tenants met de feature gate aan.
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])

    def _open_alerts(self) -> int:
        from alerts.models import Alert

        return Alert.objects.filter(
            tenant=self.tenant, alert_type="bitcoin_node_down", is_read=False
        ).count()

    @patch("payments.services_btcpay.BtcpayService.health_ok", return_value=False)
    def test_unhealthy_node_raises_alert(self, mock_health: MagicMock) -> None:
        self._run()
        self.assertEqual(self._open_alerts(), 1)

    @patch("payments.services_btcpay.BtcpayService.health_ok", return_value=False)
    def test_second_run_no_duplicate_alert(self, mock_health: MagicMock) -> None:
        self._run()
        self._run()
        self.assertEqual(self._open_alerts(), 1)

    def test_recovery_closes_alert(self) -> None:
        with patch("payments.services_btcpay.BtcpayService.health_ok", return_value=False):
            self._run()
        self.assertEqual(self._open_alerts(), 1)
        with patch("payments.services_btcpay.BtcpayService.health_ok", return_value=True):
            self._run()
        self.assertEqual(self._open_alerts(), 0)

    @patch("payments.services_btcpay.BtcpayService.health_ok", return_value=False)
    def test_unconfigured_tenant_gets_no_alert(self, mock_health: MagicMock) -> None:
        """Zonder complete koppeling is er geen uitval te melden (en config-loze
        tenants hebben de optie sowieso niet in de checkout)."""
        settings_obj = self.tenant.payment_settings
        settings_obj.btcpay_webhook_secret = ""
        settings_obj.save()
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        self._run()
        self.assertEqual(self._open_alerts(), 0)
