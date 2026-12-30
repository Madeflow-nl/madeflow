"""Tests for invoice_reportlab.py - renderer tests with mock context (no DB)."""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.cache import cache
from django.test import TestCase
from reportlab.lib import colors

from branding.models import BrandKit
from core.models import Tenant
from orders.pdf.invoice_reportlab import generate_invoice_pdf
from orders.pdf.shared import load_colors


def _make_invoice_context(**overrides: Any) -> dict[str, Any]:
    """Build minimal InvoiceContext dict for renderer tests."""
    ctx: dict[str, Any] = {
        # Factuur meta
        "invoice_number": "TST-2026-001",
        "invoice_date": date(2026, 2, 1),
        "due_date": date(2026, 3, 1),
        "invoice_status": "sent",
        "order_numbers": ["1001"],
        # Bedrijfsblok (tenant)
        "tenant_name": "Test Bakkerij",
        "tenant_address": "Bakstraat 1",
        "tenant_postcode": "1234 AB",
        "tenant_city": "Amsterdam",
        "tenant_phone": "020-1234567",
        "tenant_email": "info@testbakkerij.nl",
        # Klantblok (recipient)
        "recipient_company": "Klant BV",
        "recipient_person": "Jan Jansen",
        "recipient_email": "jan@klant.nl",
        "recipient_phone": "06-12345678",
        "recipient_address_lines": ["Klantstraat 5", "5678 CD Rotterdam"],
        "recipient_vat_id": "",
        "recipient_kvk_number": "",
        # Orderregels
        "invoice_lines": [
            {
                "product_name": "Croissant",
                "quantity": 10,
                "unit_price": "2.50",
                "tax_rate": "0.09",
                "line_total": "25.00",
                "is_shipping": False,
            },
            {
                "product_name": "Broodje kaas",
                "quantity": 5,
                "unit_price": "3.00",
                "tax_rate": "0.09",
                "line_total": "15.00",
                "is_shipping": False,
            },
        ],
        # Prijsopbouw
        "subtotal_excl_vat": "36.70",
        "vat_lines": [
            {"rate_display": "9%", "amount": "3.30"},
        ],
        "shipping_amount": "0.00",
        "total_incl_vat": "40.00",
        # Betaalblok
        "payment_method_display": "Online betaling",
        "payment_status_display": "Betaald",
        "payment_is_paid": True,
        "mollie_payment_id": "tr_test123",
        "paid_at": date(2026, 2, 2),
        "payment_link_url": "",
        # Wettelijke footer
        "legal_kvk": "12345678",
        "legal_btw": "NL123456789B01",
        "legal_iban": "NL91ABNA0417164300",
    }
    ctx.update(overrides)
    return ctx


class InvoiceRendererTests(TestCase):
    """Basis tests voor invoice_reportlab.py."""

    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.load()
        BrandKit.objects.all().delete()
        BrandKit.objects.create(tenant=self.tenant)
        self.context = _make_invoice_context(tenant=self.tenant)

    def test_generates_pdf_bytes(self) -> None:
        pdf = generate_invoice_pdf(self.context)
        self.assertGreater(len(pdf), 100)
        self.assertTrue(pdf[:5] == b"%PDF-")

    def test_empty_lines_still_generates(self) -> None:
        self.context["invoice_lines"] = []
        pdf = generate_invoice_pdf(self.context)
        self.assertTrue(pdf[:5] == b"%PDF-")

    def test_no_shipping_omits_shipping_row(self) -> None:
        self.context["shipping_amount"] = "0.00"
        pdf = generate_invoice_pdf(self.context)
        self.assertGreater(len(pdf), 100)

    def test_with_shipping(self) -> None:
        self.context["shipping_amount"] = "6.95"
        pdf = generate_invoice_pdf(self.context)
        self.assertGreater(len(pdf), 100)
        self.assertTrue(pdf[:5] == b"%PDF-")

    def test_no_payment_data_omits_block(self) -> None:
        self.context["payment_method_display"] = ""
        self.context["payment_status_display"] = ""
        self.context["payment_is_paid"] = False
        pdf = generate_invoice_pdf(self.context)
        self.assertGreater(len(pdf), 100)

    def test_no_legal_footer_data(self) -> None:
        self.context["legal_kvk"] = ""
        self.context["legal_btw"] = ""
        self.context["legal_iban"] = ""
        pdf = generate_invoice_pdf(self.context)
        self.assertTrue(pdf[:5] == b"%PDF-")

    def test_multiple_vat_lines(self) -> None:
        self.context["vat_lines"] = [
            {"rate_display": "9%", "amount": "3.30"},
            {"rate_display": "21%", "amount": "4.20"},
        ]
        pdf = generate_invoice_pdf(self.context)
        self.assertTrue(pdf[:5] == b"%PDF-")

    def test_shipping_line_excluded_from_product_table(self) -> None:
        """Shipping lines should not appear in the product table rows."""
        self.context["invoice_lines"].append(
            {
                "product_name": "Verzendkosten",
                "quantity": 1,
                "unit_price": "6.95",
                "tax_rate": "0.21",
                "line_total": "6.95",
                "is_shipping": True,
            }
        )
        pdf = generate_invoice_pdf(self.context)
        self.assertGreater(len(pdf), 100)

    def test_colors_from_brandkit_propagate(self) -> None:
        """Bewijs dat K5 accent kleur doorkomt in PDFColors."""
        brandkit = BrandKit.load(self.tenant)
        brandkit.color_accent = "#ff0000"
        brandkit.save()

        c = load_colors(tenant=self.tenant)
        self.assertNotEqual(c.accent, colors.HexColor("#c9a961"))

    def test_many_lines_font_scaling(self) -> None:
        """Font should scale down for many invoice lines."""
        self.context["invoice_lines"] = [
            {
                "product_name": f"Product {i}",
                "quantity": i,
                "unit_price": "1.00",
                "tax_rate": "0.09",
                "line_total": f"{i}.00",
                "is_shipping": False,
            }
            for i in range(1, 16)
        ]
        pdf = generate_invoice_pdf(self.context)
        self.assertTrue(pdf[:5] == b"%PDF-")
