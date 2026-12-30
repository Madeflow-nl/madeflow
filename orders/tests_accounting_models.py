"""Tests for accounting models, Invoice sync methods, and to_export_dict."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingSyncLog, Invoice, Order


class TenantAccountingEnabledTests(MadeFlowTestCase):
    """Test Tenant.accounting_enabled field."""

    def test_default_is_false(self) -> None:
        self.assertFalse(self.tenant.accounting_enabled)

    def test_can_enable(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.accounting_enabled)


class AccountingConfigTests(MadeFlowTestCase):
    """Test AccountingConfig model."""

    def test_create_config(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
        )
        self.assertEqual(config.tenant, self.tenant)
        self.assertEqual(config.provider, "moneybird")
        self.assertTrue(config.is_active)

    def test_onetoone_reverse(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
        )
        self.assertEqual(self.tenant.accounting_config.provider, "exact")


class AccountingSyncLogTests(MadeFlowTestCase):
    """Test AccountingSyncLog model."""

    def _create_invoice(self) -> Invoice:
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
            invoice_number="MF-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )

    def test_create_log_entry(self) -> None:
        invoice = self._create_invoice()
        log = AccountingSyncLog.objects.create(
            invoice=invoice,
            status="synced",
            provider="moneybird",
        )
        self.assertEqual(log.invoice, invoice)
        self.assertEqual(log.status, "synced")

    def test_ordering_newest_first(self) -> None:
        invoice = self._create_invoice()
        log1 = AccountingSyncLog.objects.create(
            invoice=invoice, status="failed", provider="moneybird"
        )
        log2 = AccountingSyncLog.objects.create(
            invoice=invoice, status="synced", provider="moneybird"
        )
        logs = list(AccountingSyncLog.objects.filter(invoice=invoice))
        self.assertEqual(logs[0].pk, log2.pk)
        self.assertEqual(logs[1].pk, log1.pk)


class InvoiceSyncMethodTests(MadeFlowTestCase):
    """Test Invoice mark_synced, mark_sync_failed, reset_sync."""

    def setUp(self) -> None:
        super().setUp()
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )

    def test_mark_synced(self) -> None:
        self.invoice.mark_synced("ext-123")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "synced")
        self.assertEqual(self.invoice.accounting_external_id, "ext-123")
        self.assertIsNotNone(self.invoice.accounting_synced_at)

    def test_mark_sync_failed_increments(self) -> None:
        self.invoice.mark_sync_failed()
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "failed")
        self.assertEqual(self.invoice.accounting_sync_attempts, 1)

    def test_mark_sync_failed_permanent_after_5(self) -> None:
        for _ in range(5):
            self.invoice.mark_sync_failed()
            self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "failed_permanent")
        self.assertEqual(self.invoice.accounting_sync_attempts, 5)

    def test_reset_sync(self) -> None:
        self.invoice.accounting_sync_status = "failed"
        self.invoice.accounting_sync_attempts = 3
        self.invoice.save(update_fields=["accounting_sync_status", "accounting_sync_attempts"])
        self.invoice.reset_sync()
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "pending")
        self.assertEqual(self.invoice.accounting_sync_attempts, 0)


class InvoiceExportDictTests(MadeFlowTestCase):
    """Test to_export_dict() extension."""

    def test_export_dict_has_new_fields(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            order_number="MF-2026-0042",
        )
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )
        order.invoice = invoice
        order.save(update_fields=["invoice"])

        export = invoice.to_export_dict()
        self.assertEqual(export["currency"], "EUR")
        self.assertIsInstance(export["payment_term_days"], int)
        self.assertEqual(export["order_numbers"], ["MF-2026-0042"])
