"""Tests for invoice detail page view."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import Invoice


class InvoiceDetailViewTests(MadeFlowTestCase):
    """Tests voor /orders/facturen/<id>/ detail page per status."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()

        today = date.today()

        self.line_items = [
            {
                "product_name": "Brood",
                "quantity": 10,
                "unit_price": "2.50",
                "tax_rate": "0.0900",
                "line_total": "25.00",
                "line_tax": "2.25",
                "is_shipping": False,
            }
        ]
        self.vat_breakdown = [
            {"rate": "0.0900", "rate_display": "9%", "base": "25.00", "amount": "2.25"}
        ]
        self.recipient_snapshot = {
            "company": "Bakkerij Test",
            "person": "Jan Bakker",
            "email": "jan@example.com",
            "phone": "0612345678",
            "address_lines": ["Broodstraat 1", "1234 AB Amsterdam"],
            "vat_id": "NL123456789B01",
            "kvk_number": "",
        }

        # Draft invoice
        self.inv_draft = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0001",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("25.00"),
            total_vat=Decimal("2.25"),
            total_incl_vat=Decimal("27.25"),
            is_paid=False,
            line_items=self.line_items,
            vat_breakdown=self.vat_breakdown,
            recipient_snapshot=self.recipient_snapshot,
        )

        # Sent invoice
        self.inv_sent = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0002",
            invoice_date=today - timedelta(days=5),
            due_date=today + timedelta(days=25),
            total_excl_vat=Decimal("25.00"),
            total_vat=Decimal("2.25"),
            total_incl_vat=Decimal("27.25"),
            is_paid=False,
            sent_at=timezone.now() - timedelta(days=5),
            line_items=self.line_items,
            vat_breakdown=self.vat_breakdown,
            recipient_snapshot=self.recipient_snapshot,
        )

        # Paid invoice
        self.inv_paid = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0003",
            invoice_date=today - timedelta(days=30),
            due_date=today - timedelta(days=1),
            total_excl_vat=Decimal("25.00"),
            total_vat=Decimal("2.25"),
            total_incl_vat=Decimal("27.25"),
            is_paid=True,
            line_items=self.line_items,
            vat_breakdown=self.vat_breakdown,
            recipient_snapshot=self.recipient_snapshot,
        )

        # Overdue invoice
        self.inv_overdue = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0004",
            invoice_date=today - timedelta(days=60),
            due_date=today - timedelta(days=30),
            total_excl_vat=Decimal("25.00"),
            total_vat=Decimal("2.25"),
            total_incl_vat=Decimal("27.25"),
            is_paid=False,
            # Verstuurd: zonder verzenddatum is een factuur geen achterstand
            # maar een concept, en toont de pagina "Concept" i.p.v. "Te laat".
            sent_at=timezone.now() - timedelta(days=45),
            line_items=self.line_items,
            vat_breakdown=self.vat_breakdown,
            recipient_snapshot=self.recipient_snapshot,
        )

    def _url(self, invoice_id: int) -> str:
        return f"/orders/facturen/{invoice_id}/"

    def test_detail_draft(self) -> None:
        resp = self.client.get(self._url(self.inv_draft.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "MF-2026-0001")
        self.assertContains(resp, "Concept")
        self.assertContains(resp, "Versturen")
        self.assertContains(resp, "Concept verwijderen")
        self.assertContains(resp, "Bakkerij Test")
        self.assertContains(resp, "Brood")

    def test_detail_sent(self) -> None:
        resp = self.client.get(self._url(self.inv_sent.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "MF-2026-0002")
        self.assertContains(resp, "Open")
        self.assertContains(resp, "Markeer als betaald")
        self.assertContains(resp, "Herinnering sturen")
        self.assertContains(resp, "Correctie maken")

    def test_detail_paid(self) -> None:
        resp = self.client.get(self._url(self.inv_paid.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "MF-2026-0003")
        self.assertContains(resp, "Betaald")
        # Specifiek de factuur-eigen verstuur-knop; niet de globale support-modal-knop
        # (die heeft ook tekst "Versturen", zie templates/includes/_whatsapp_support.html).
        self.assertNotContains(resp, 'onclick="sendInvoice()">Versturen</button>')
        self.assertNotContains(resp, "Markeer als betaald")

    def test_detail_overdue(self) -> None:
        resp = self.client.get(self._url(self.inv_overdue.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "MF-2026-0004")
        self.assertContains(resp, "Te laat")
        self.assertContains(resp, "Markeer als betaald")
        self.assertContains(resp, "Herinnering sturen")


class InvoiceDetailSyncBadgeTests(MadeFlowTestCase):
    """De boekhoud-sync-badge leest invoice.accounting_sync_status en rendert."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()

    def _create_invoice(self, **kwargs: Any) -> Invoice:
        """Create an invoice on self.tenant with sensible defaults."""
        today = date.today()
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "invoice_number": "MF-2026-0099",
            "invoice_date": today,
            "due_date": today + timedelta(days=14),
            "total_excl_vat": Decimal("50.00"),
            "total_vat": Decimal("4.50"),
            "total_incl_vat": Decimal("54.50"),
            "line_items": [],
            "vat_breakdown": [],
            "recipient_snapshot": {"person": "Test Klant"},
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _url(self, invoice_id: int) -> str:
        return f"/orders/facturen/{invoice_id}/"

    def test_synced_shows_gesynct_badge(self) -> None:
        """status 'synced' -> 'Gesynct' staat in de respons."""
        invoice = self._create_invoice(accounting_sync_status="synced")
        resp = self.client.get(self._url(invoice.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Gesynct")

    def test_failed_shows_mislukt_badge(self) -> None:
        """status 'failed' -> 'Sync mislukt' staat in de respons."""
        invoice = self._create_invoice(accounting_sync_status="failed")
        resp = self.client.get(self._url(invoice.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Sync mislukt")

    def test_skipped_shows_no_sync_badge(self) -> None:
        """status 'skipped' -> geen sync-badge zichtbaar."""
        invoice = self._create_invoice(accounting_sync_status="skipped")
        resp = self.client.get(self._url(invoice.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Gesynct")
        self.assertNotContains(resp, "Sync mislukt")

    def test_other_tenant_invoice_not_accessible(self) -> None:
        """Factuur van een andere tenant -> 404, geen sync-status zichtbaar."""
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="ander",
            domain_verified=True,
        )
        other_invoice = self._create_invoice(
            invoice_number="MF-2099-9999",
            tenant=other_tenant,
            accounting_sync_status="synced",
        )
        resp = self.client.get(self._url(other_invoice.pk))
        self.assertEqual(resp.status_code, 404)
