"""Tests for credit note UI endpoint (invoice_create_credit_note)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice


class CreditNoteEndpointTestBase(MadeFlowTestCase):
    """Shared setup for credit note endpoint tests."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        self.sent_invoice = self._create_invoice(
            invoice_number="MF-2026-0001",
            sent_at=timezone.now(),
        )
        self.url = reverse(
            "orders:invoice_create_credit_note",
            args=[self.sent_invoice.pk],
        )

    def _create_invoice(self, **kwargs: Any) -> Invoice:
        """Create an invoice with sensible defaults."""
        defaults: dict[str, Any] = {
            "invoice_number": "MF-2026-0099",
            "tenant": self.tenant,
            "invoice_date": date.today(),
            "due_date": date.today() + timedelta(days=14),
            "total_excl_vat": Decimal("50.00"),
            "total_vat": Decimal("4.50"),
            "total_incl_vat": Decimal("54.50"),
            "line_items": [
                {
                    "product_name": "Brood",
                    "quantity": 5,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                },
                {
                    "product_name": "Croissant",
                    "quantity": 10,
                    "unit_price": "2.50",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                },
            ],
            "vat_breakdown": [
                {"rate": "0.0900", "rate_display": "9%", "base": "50.00", "amount": "4.50"}
            ],
            "recipient_snapshot": {
                "company": "",
                "person": "Test Klant",
                "email": "test@example.com",
                "phone": "",
                "address_lines": ["Teststraat 1", "1234 AB Teststad"],
                "vat_id": "",
                "kvk_number": "",
            },
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _post_json(self, url: str, data: dict[str, Any]) -> Any:
        """POST JSON to endpoint."""
        return self.client.post(
            url,
            data=json.dumps(data),
            content_type="application/json",
        )


class CreditNoteEndpointHappyPathTest(CreditNoteEndpointTestBase):
    """Tests for successful credit note creation via API."""

    def test_create_credit_note_success(self) -> None:
        """POST met geldige correctie -> 200 + credit note aangemaakt."""
        resp = self._post_json(
            self.url,
            {
                "corrections": [{"line_index": 0, "new_quantity": 3}],
                "reason": "2 broden te veel",
            },
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertIn("credit_note_id", data)
        self.assertIn("credit_note_url", data)

        # Credit note daadwerkelijk aangemaakt
        cn = Invoice.objects.get(pk=data["credit_note_id"])
        self.assertTrue(cn.is_credit_note)
        self.assertEqual(cn.credit_for_id, self.sent_invoice.pk)
        self.assertEqual(cn.correction_reason, "2 broden te veel")

    def test_redirect_url_format(self) -> None:
        """credit_note_url is een geldige factuur detail URL."""
        resp = self._post_json(
            self.url,
            {
                "corrections": [{"line_index": 0, "new_quantity": 3}],
            },
        )

        data = resp.json()
        cn = Invoice.objects.get(pk=data["credit_note_id"])
        expected_url = reverse("orders:invoice_detail", args=[cn.pk])
        self.assertEqual(data["credit_note_url"], expected_url)


class CreditNoteEndpointValidationTest(CreditNoteEndpointTestBase):
    """Tests for validation errors via API."""

    def test_no_changes_returns_400(self) -> None:
        """Geen wijzigingen -> 400."""
        resp = self._post_json(
            self.url,
            {
                "corrections": [{"line_index": 0, "new_quantity": 5}],
            },
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_paid_invoice_allowed(self) -> None:
        """Credit note op betaalde factuur mag: creditfactuur betekent geld terug."""
        paid = self._create_invoice(
            invoice_number="MF-2026-0002",
            is_paid=True,
            paid_at=timezone.now(),
            sent_at=timezone.now(),
        )
        url = reverse("orders:invoice_create_credit_note", args=[paid.pk])

        resp = self._post_json(
            url,
            {
                "corrections": [{"line_index": 0, "new_quantity": 3}],
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["success"])

    def test_draft_invoice_returns_400(self) -> None:
        """Credit note op concept factuur -> 400."""
        draft = self._create_invoice(invoice_number="MF-2026-0003")
        url = reverse("orders:invoice_create_credit_note", args=[draft.pk])

        resp = self._post_json(
            url,
            {
                "corrections": [{"line_index": 0, "new_quantity": 3}],
            },
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("draft", resp.json()["error"])

    def test_invalid_json_returns_400(self) -> None:
        """Ongeldige JSON -> 400."""
        resp = self.client.post(
            self.url,
            data="niet-json",
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_empty_corrections_returns_400(self) -> None:
        """Lege correcties -> 400."""
        resp = self._post_json(self.url, {"corrections": []})
        self.assertEqual(resp.status_code, 400)

    def test_quantity_increase_returns_400(self) -> None:
        """Aantal omhoog -> 400."""
        resp = self._post_json(
            self.url,
            {
                "corrections": [{"line_index": 0, "new_quantity": 10}],
            },
        )
        self.assertEqual(resp.status_code, 400)


class CreditNoteEndpointAuthTest(CreditNoteEndpointTestBase):
    """Tests for authentication/authorization."""

    def test_anonymous_redirects(self) -> None:
        """Niet-ingelogd -> redirect naar login."""
        anon = Client()
        resp = anon.post(
            self.url,
            data=json.dumps({"corrections": [{"line_index": 0, "new_quantity": 3}]}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 302)

    def test_get_not_allowed(self) -> None:
        """GET -> 405."""
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 405)
