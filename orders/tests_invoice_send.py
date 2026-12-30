"""Tests for invoice send and reminder API endpoints."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice


class InvoiceSendTests(MadeFlowTestCase):
    """Tests voor /orders/facturen/api/<id>/send/ endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()

        today = date.today()
        self.snapshot = {
            "company": "Bakkerij Test",
            "person": "Jan Bakker",
            "email": "jan@example.com",
        }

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
            recipient_snapshot=self.snapshot,
        )

    def _url(self, invoice_id: int, force: bool = False) -> str:
        url = f"/orders/facturen/api/{invoice_id}/send/"
        if force:
            url += "?force=true"
        return url

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_send_happy(self, mock_send: object) -> None:
        resp = self.client.post(self._url(self.invoice.pk))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertIn("sent_at", data)
        self.assertEqual(data["recipient_email"], "jan@example.com")

    def test_send_already_sent(self) -> None:
        self.invoice.sent_at = timezone.now() - timedelta(days=1)
        self.invoice.save(update_fields=["sent_at"])

        resp = self.client.post(self._url(self.invoice.pk))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["already_sent"])
        self.assertIn("sent_at", data)

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_send_force(self, mock_send: object) -> None:
        self.invoice.sent_at = timezone.now() - timedelta(days=1)
        self.invoice.save(update_fields=["sent_at"])

        resp = self.client.post(self._url(self.invoice.pk, force=True))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])


class InvoiceReminderTests(MadeFlowTestCase):
    """Tests voor /orders/facturen/api/<id>/send-reminder/ endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()

        today = date.today()
        self.snapshot = {
            "company": "Bakkerij Test",
            "person": "Jan Bakker",
            "email": "jan@example.com",
        }

        # Sent invoice (open, not overdue)
        self.inv_sent = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0020",
            invoice_date=today - timedelta(days=5),
            due_date=today + timedelta(days=25),
            total_excl_vat=Decimal("25.00"),
            total_vat=Decimal("2.25"),
            total_incl_vat=Decimal("27.25"),
            is_paid=False,
            sent_at=timezone.now() - timedelta(days=5),
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot=self.snapshot,
        )

        # Paid invoice
        self.inv_paid = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0021",
            invoice_date=today - timedelta(days=30),
            due_date=today - timedelta(days=1),
            total_excl_vat=Decimal("25.00"),
            total_vat=Decimal("2.25"),
            total_incl_vat=Decimal("27.25"),
            is_paid=True,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot=self.snapshot,
        )

    def _url(self, invoice_id: int) -> str:
        return f"/orders/facturen/api/{invoice_id}/send-reminder/"

    @patch("orders.services.invoice_reminders.send_reminder", return_value=True)
    def test_reminder_happy(self, mock_send: object) -> None:
        resp = self.client.post(self._url(self.inv_sent.pk))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])

    def test_reminder_on_paid_returns_400(self) -> None:
        resp = self.client.post(self._url(self.inv_paid.pk))
        self.assertEqual(resp.status_code, 400)
        data = resp.json()
        self.assertIn("error", data)


class InvoiceSendDunningTests(MadeFlowTestCase):
    """Tests voor /orders/facturen/api/<id>/send-dunning/ endpoint.

    De aanmaning is het enige punt in de ladder waar een mens moet handelen; het
    endpoint controleert alle drie de voorwaarden zelf en vertrouwt niet op de
    knop die de UI toont.
    """

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()

        today = date.today()
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0099",
            invoice_date=today - timedelta(days=60),
            due_date=today - timedelta(days=45),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={"company": "Bakkerij Test", "email": "jan@example.com"},
            sent_at=timezone.now() - timedelta(days=60),
            reminder_count=2,
            last_reminder_sent_at=timezone.now() - timedelta(days=10),
            dunning_ready_at=timezone.now() - timedelta(days=3),
        )

    def _url(self, invoice_id: int) -> str:
        return f"/orders/facturen/api/{invoice_id}/send-dunning/"

    def test_sends_staged_dunning(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            resp = self.client.post(self._url(self.invoice.pk))

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["success"])
        self.assertEqual(mock_enqueue.call_args.kwargs["context_ids"]["reminder_stage"], 3)
        self.invoice.refresh_from_db()
        self.assertIsNotNone(self.invoice.dunning_sent_at)

    def test_reminder_counter_untouched_by_dunning(self) -> None:
        """De aanmaning is een eigen spoor, geen derde herinnering."""
        with patch("notifications.email_queue.enqueue.enqueue"):
            self.client.post(self._url(self.invoice.pk))

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.reminder_count, 2)

    def test_rejects_when_not_staged(self) -> None:
        self.invoice.dunning_ready_at = None
        self.invoice.save(update_fields=["dunning_ready_at"])

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            resp = self.client.post(self._url(self.invoice.pk))

        self.assertEqual(resp.status_code, 400)
        mock_enqueue.assert_not_called()

    def test_rejects_second_send(self) -> None:
        self.invoice.dunning_sent_at = timezone.now()
        self.invoice.save(update_fields=["dunning_sent_at"])

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            resp = self.client.post(self._url(self.invoice.pk))

        self.assertEqual(resp.status_code, 400)
        mock_enqueue.assert_not_called()

    def test_rejects_paid_invoice(self) -> None:
        """Betaald tussen klaarzetten en versturen: geen aanmaning meer."""
        self.invoice.is_paid = True
        self.invoice.paid_at = timezone.now()
        self.invoice.save(update_fields=["is_paid", "paid_at"])

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            resp = self.client.post(self._url(self.invoice.pk))

        self.assertEqual(resp.status_code, 400)
        mock_enqueue.assert_not_called()

    def test_get_not_allowed(self) -> None:
        resp = self.client.get(self._url(self.invoice.pk))
        self.assertEqual(resp.status_code, 405)

    def test_other_tenant_invoice_not_found(self) -> None:
        """Tenant-isolatie: een factuur van een andere tenant bestaat hier niet."""
        from core.models import Tenant

        other = Tenant.objects.create(name="Ander", slug="ander", domain="ander.test")
        other_invoice = Invoice.objects.create(
            tenant=other,
            invoice_number="AND-2026-0001",
            invoice_date=date.today(),
            due_date=date.today(),
            total_excl_vat=Decimal("1.00"),
            total_vat=Decimal("0.09"),
            total_incl_vat=Decimal("1.09"),
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={"email": "x@example.com"},
            dunning_ready_at=timezone.now(),
        )

        resp = self.client.post(self._url(other_invoice.pk))
        self.assertEqual(resp.status_code, 404)

    def test_send_is_logged(self) -> None:
        from core.models.activity import ActivityLog

        with patch("notifications.email_queue.enqueue.enqueue"):
            self.client.post(self._url(self.invoice.pk))

        entry = ActivityLog.objects.filter(
            tenant=self.tenant, action="invoice_dunning_sent"
        ).first()
        assert entry is not None
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(entry.target_label, "MF-2026-0099")
