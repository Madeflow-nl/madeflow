"""Tests voor enqueue_invoice_email: het cron-pad dat de factuurmail in de queue zet.

Persist (PDF + betaallink) en enqueue worden gemockt; dit test de orchestratie:
recipient-resolutie, idempotency-key, payload, sent_at en soft-fail. De renderer en
de echte queue zijn elders getest (tests_invoice_renderer / tests_email_queue).
"""

from __future__ import annotations

from unittest.mock import patch

from orders.models import Invoice
from orders.services.invoice_email import enqueue_invoice_email
from orders.services.invoice_service import create_invoice_for_orders
from orders.tests_invoice_service import InvoiceServiceTestBase


class EnqueueInvoiceEmailTests(InvoiceServiceTestBase):
    """Het cron-enqueue-pad persisteert en plant in, soft-fail bij een persist-fout."""

    def _invoice(self) -> Invoice:
        order = self._create_order_with_lines(status="completed", payment_method="on_account")
        return create_invoice_for_orders([order], self.tenant)

    def test_persists_and_enqueues_invoice_send(self) -> None:
        invoice = self._invoice()

        with (
            patch("orders.services.invoice_email._ensure_pdf") as mock_pdf,
            patch("orders.services.invoice_email.create_invoice_payment_link") as mock_link,
            patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue,
        ):
            result = enqueue_invoice_email(invoice, countdown=1.5)

        self.assertTrue(result)
        mock_pdf.assert_called_once()
        mock_link.assert_called_once()  # onbetaalde factuur -> betaallink aangemaakt
        _args, kwargs = mock_enqueue.call_args
        self.assertEqual(kwargs["mail_type"], "invoice_send")
        self.assertEqual(kwargs["context_ids"], {"invoice_id": invoice.id})
        self.assertEqual(kwargs["idempotency_key"], f"invoice-send:{invoice.id}")
        self.assertEqual(kwargs["countdown"], 1.5)

        invoice.refresh_from_db()
        self.assertIsNotNone(invoice.sent_at)

    def test_no_recipient_returns_false(self) -> None:
        invoice = self._invoice()
        invoice.recipient_snapshot = {}
        invoice.save(update_fields=["recipient_snapshot"])

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            result = enqueue_invoice_email(invoice)

        self.assertFalse(result)
        mock_enqueue.assert_not_called()

    def test_persist_failure_soft_fails(self) -> None:
        """Een fout in de persist-stap (bv. :ro media) geeft False, niet een crash."""
        invoice = self._invoice()

        with (
            patch("orders.services.invoice_email._ensure_pdf", side_effect=OSError("ro media")),
            patch("orders.services.invoice_email.create_invoice_payment_link"),
            patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue,
        ):
            result = enqueue_invoice_email(invoice)

        self.assertFalse(result)
        mock_enqueue.assert_not_called()
        invoice.refresh_from_db()
        self.assertIsNone(invoice.sent_at)
