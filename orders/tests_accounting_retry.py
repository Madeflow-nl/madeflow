"""Tests for accounting retry management command and alert integration."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, Invoice, Order


class RetryCommandTests(MadeFlowTestCase):
    """Test retry_accounting_syncs management command."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"access_token": "t", "expires_at": 9999999999, "administration_id": "1"},
        )

    def _create_invoice(self, *, sync_status: str = "failed") -> Invoice:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=f"MF-{Invoice.objects.count() + 1}",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            accounting_sync_status=sync_status,
        )
        order.invoice = invoice
        order.save(update_fields=["invoice"])
        return invoice

    @patch("orders.services.providers.moneybird.ensure_invoice_open")
    @patch("orders.services.providers.moneybird.push_invoice", return_value="mb-1")
    def test_command_retries_failed(self, mock_push: object, mock_open: object) -> None:
        self._create_invoice(sync_status="failed")
        out = StringIO()
        call_command("retry_accounting_syncs", stdout=out)
        self.assertIn("1 retried", out.getvalue())
        self.assertIn("1 succeeded", out.getvalue())

    def test_command_skips_inactive_configs(self) -> None:
        self.config.is_active = False
        self.config.save(update_fields=["is_active"])
        self._create_invoice(sync_status="failed")
        out = StringIO()
        call_command("retry_accounting_syncs", stdout=out)
        self.assertIn("0 retried", out.getvalue())

    def test_command_skips_failed_permanent(self) -> None:
        self._create_invoice(sync_status="failed_permanent")
        out = StringIO()
        call_command("retry_accounting_syncs", stdout=out)
        self.assertIn("0 retried", out.getvalue())


class SyncAlertTests(MadeFlowTestCase):
    """Test accounting sync alert creation and dismissal."""

    def _create_invoice(self, *, sync_status: str = "failed") -> Invoice:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=f"MF-{Invoice.objects.count() + 1}",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            accounting_sync_status=sync_status,
        )

    def test_alert_created_on_failed_syncs(self) -> None:
        self._create_invoice(sync_status="failed")
        AlertService.create_or_update_sync_alert(self.tenant)
        alert = Alert.objects.filter(
            tenant=self.tenant, alert_type="accounting_sync_failed", is_read=False
        ).first()
        self.assertIsNotNone(alert)
        self.assertIn("1 factuur", alert.title)  # type: ignore[union-attr]

    def test_alert_dismissed_when_no_failures(self) -> None:
        self._create_invoice(sync_status="failed")
        AlertService.create_or_update_sync_alert(self.tenant)
        # Fix the invoice
        Invoice.objects.filter(tenant=self.tenant).update(accounting_sync_status="synced")
        AlertService.create_or_update_sync_alert(self.tenant)
        alert = Alert.objects.filter(
            tenant=self.tenant, alert_type="accounting_sync_failed", is_read=False
        ).first()
        self.assertIsNone(alert)

    def test_alert_updates_count(self) -> None:
        self._create_invoice(sync_status="failed")
        AlertService.create_or_update_sync_alert(self.tenant)
        self._create_invoice(sync_status="failed")
        AlertService.create_or_update_sync_alert(self.tenant)
        alerts = Alert.objects.filter(
            tenant=self.tenant, alert_type="accounting_sync_failed", is_read=False
        )
        self.assertEqual(alerts.count(), 1)
        self.assertIn("2 facturen", alerts.first().title)  # type: ignore[union-attr]
