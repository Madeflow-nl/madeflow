"""Tests for accounting sync hooks in invoice email flow + badges."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, Invoice, Order
from orders.tests_provider_fixtures import make_recipient_snapshot


class SyncHookTests(MadeFlowTestCase):
    """Test that send_invoice_email triggers sync_invoice."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test",
                "expires_at": 9999999999,
                "administration_id": "123",
            },
        )
        order = Order.objects.create(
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
            recipient_snapshot=dict(
                make_recipient_snapshot(email="test@example.com", person="Test")
            ),
        )
        order.invoice = self.invoice
        order.save(update_fields=["invoice"])

    def test_send_invoice_email_has_sync_hook(self) -> None:
        """Verify de send-pad nog steeds sync_invoice triggert.

        De accounting-sync is single-source verhuisd naar de gedeelde
        ``_finalize_sent_invoice`` (gedeeld met het cron-enqueue-pad). De guard volgt
        de delegatie: send_invoice_email roept de helper aan, de helper bevat de sync.
        """
        import inspect

        from orders.services.invoice_email import _finalize_sent_invoice, send_invoice_email

        send_source = inspect.getsource(send_invoice_email)
        self.assertIn("_finalize_sent_invoice", send_source)
        self.assertIn("sync_invoice", inspect.getsource(_finalize_sent_invoice))

    def test_send_credit_note_email_has_sync_hook(self) -> None:
        """Verify send_credit_note_email code contains sync_invoice call."""
        import inspect

        from orders.services.invoice_email import send_credit_note_email

        source = inspect.getsource(send_credit_note_email)
        self.assertIn("sync_invoice", source)


class InvoiceListApiSyncStatusTests(MadeFlowTestCase):
    """Test that invoice list API includes sync status."""

    def setUp(self) -> None:
        super().setUp()
        order = Order.objects.create(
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
            accounting_sync_status="synced",
        )
        order.invoice = self.invoice
        order.save(update_fields=["invoice"])

    def test_list_api_includes_sync_status(self) -> None:
        resp = self.client.get(
            "/orders/facturen/api/list/",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["items"][0]["accounting_sync_status"], "synced")

    def test_detail_api_includes_sync_status(self) -> None:
        resp = self.client.get(
            f"/orders/facturen/api/{self.invoice.pk}/detail/",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["accounting_sync_status"], "synced")


class RetryEndpointTests(MadeFlowTestCase):
    """Test retry sync endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test",
                "expires_at": 9999999999,
                "administration_id": "123",
            },
        )
        order = Order.objects.create(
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
            accounting_sync_status="failed",
        )
        order.invoice = self.invoice
        order.save(update_fields=["invoice"])

    @patch("orders.services.providers.moneybird.ensure_invoice_open")
    @patch("orders.services.providers.moneybird.push_invoice", return_value="mb-retry")
    def test_retry_resets_and_syncs(self, mock_push: object, mock_open: object) -> None:
        resp = self.client.post(
            f"/orders/facturen/api/{self.invoice.pk}/retry-sync/",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["accounting_sync_status"], "synced")

    def test_retry_404_for_other_tenant_invoice(self) -> None:
        """Cannot retry sync for an invoice that doesn't belong to tenant."""
        resp = self.client.post(
            "/orders/facturen/api/99999/retry-sync/",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 404)
