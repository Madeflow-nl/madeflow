"""Tests for invoice delete-draft endpoint."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from django.core.files.base import ContentFile
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from core.test_utils import TempMediaMixin
from orders.models import Invoice, Order


class InvoiceDeleteDraftTests(TempMediaMixin, MadeFlowTestCase):
    """Tests voor /orders/facturen/api/<id>/delete-draft/ endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()

        today = date.today()

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("27.25"),
        )

        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0010",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("25.00"),
            total_vat=Decimal("2.25"),
            total_incl_vat=Decimal("27.25"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={"person": "Test"},
        )
        self.order.invoice = self.invoice
        self.order.save(update_fields=["invoice"])

    def _url(self, invoice_id: int) -> str:
        return f"/orders/facturen/api/{invoice_id}/delete-draft/"

    def test_delete_draft_ok(self) -> None:
        resp = self.client.post(self._url(self.invoice.pk))
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertTrue(data["ok"])
        self.assertEqual(data["redirect_url"], f"/orders/{self.order.pk}/")

        # Invoice deleted
        self.assertFalse(Invoice.objects.filter(pk=self.invoice.pk).exists())
        # Order.invoice reset
        self.order.refresh_from_db()
        self.assertIsNone(self.order.invoice)

    def test_delete_sent_returns_400(self) -> None:
        self.invoice.sent_at = timezone.now()
        self.invoice.save(update_fields=["sent_at"])

        resp = self.client.post(self._url(self.invoice.pk))
        self.assertEqual(resp.status_code, 409)

    def test_delete_paid_returns_400(self) -> None:
        self.invoice.is_paid = True
        self.invoice.paid_at = timezone.now()
        self.invoice.save(update_fields=["is_paid", "paid_at"])

        resp = self.client.post(self._url(self.invoice.pk))
        self.assertEqual(resp.status_code, 409)

    def test_concurrent_status_change_returns_409(self) -> None:
        """Simulate race condition: invoice was sent between page load and POST."""
        self.invoice.sent_at = timezone.now()
        self.invoice.save(update_fields=["sent_at"])

        resp = self.client.post(self._url(self.invoice.pk))
        self.assertEqual(resp.status_code, 409)
        data = json.loads(resp.content)
        self.assertIn("gewijzigd", data["error"])
        # Invoice still exists
        self.assertTrue(Invoice.objects.filter(pk=self.invoice.pk).exists())

    def test_file_cleanup(self) -> None:
        """PDF file should be deleted from disk when draft is deleted."""
        self.invoice.pdf_file.save("test.pdf", ContentFile(b"%PDF-test"), save=True)
        file_path = self.invoice.pdf_file.path

        import os

        self.assertTrue(os.path.exists(file_path))

        resp = self.client.post(self._url(self.invoice.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(os.path.exists(file_path))

    def test_delete_without_orders_redirects_to_list(self) -> None:
        """Invoice without linked orders should redirect to invoice list."""
        self.order.invoice = None
        self.order.save(update_fields=["invoice"])

        resp = self.client.post(self._url(self.invoice.pk))
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["redirect_url"], "/orders/facturen/")
