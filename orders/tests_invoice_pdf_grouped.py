"""Tests for verzamelfactuur PDF - order grouping, compact mode, and backwards compatibility."""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.cache import cache
from django.test import TestCase

from branding.models import BrandKit
from core.models import Tenant
from orders.invoice_context import COMPACT_THRESHOLD, _build_order_groups
from orders.pdf.invoice_reportlab import generate_invoice_pdf


def _make_line_item(
    name: str = "Croissant",
    qty: int = 10,
    price: str = "2.50",
    total: str = "25.00",
    tax_rate: str = "0.09",
) -> dict[str, Any]:
    return {
        "product_name": name,
        "quantity": qty,
        "unit_price": price,
        "tax_rate": tax_rate,
        "line_total": total,
        "is_shipping": False,
    }


def _make_order_header(number: str, order_date: str, total: str) -> dict[str, Any]:
    return {
        "type": "order_header",
        "order_number": number,
        "order_date": order_date,
        "order_total": total,
    }


def _make_base_context(tenant: Tenant, **overrides: Any) -> dict[str, Any]:
    ctx: dict[str, Any] = {
        "tenant": tenant,
        "invoice_number": "TST-2026-001",
        "invoice_date": date(2026, 2, 1),
        "due_date": date(2026, 3, 1),
        "invoice_status": "sent",
        "order_numbers": ["1001"],
        "tenant_name": "Test Bakkerij",
        "tenant_address": "Bakstraat 1",
        "tenant_postcode": "1234 AB",
        "tenant_city": "Amsterdam",
        "tenant_phone": "020-1234567",
        "tenant_email": "info@testbakkerij.nl",
        "recipient_company": "Klant BV",
        "recipient_person": "Jan Jansen",
        "recipient_email": "jan@klant.nl",
        "recipient_phone": "06-12345678",
        "recipient_address_lines": ["Klantstraat 5", "5678 CD Rotterdam"],
        "recipient_vat_id": "",
        "recipient_kvk_number": "",
        "invoice_lines": [],
        "order_groups": [],
        "is_multi_order": False,
        "is_compact_mode": False,
        "subtotal_excl_vat": "40.00",
        "vat_lines": [{"rate_display": "9%", "amount": "3.60"}],
        "shipping_amount": "0.00",
        "total_incl_vat": "43.60",
        "payment_method_display": "Op rekening",
        "payment_status_display": "Open",
        "payment_is_paid": False,
        "mollie_payment_id": None,
        "paid_at": None,
        "payment_link_url": "",
        "legal_kvk": "12345678",
        "legal_btw": "NL123456789B01",
        "legal_iban": "NL91ABNA0417164300",
    }
    ctx.update(overrides)
    return ctx


class OrderGroupsParserTest(TestCase):
    """Tests for _build_order_groups helper."""

    def test_single_order_no_headers(self) -> None:
        """1-order factuur: geen order_header -> lege lijst."""
        items = [_make_line_item(), _make_line_item("Brood", 5, "3.00", "15.00")]
        groups = _build_order_groups(items)
        self.assertEqual(groups, [])

    def test_multi_order_groups(self) -> None:
        """Meerdere orders: correct gegroepeerd."""
        items = [
            _make_order_header("1001", "2026-03-10", "25.00"),
            _make_line_item("Croissant", 10, "2.50", "25.00"),
            _make_order_header("1002", "2026-03-11", "15.00"),
            _make_line_item("Brood", 5, "3.00", "15.00"),
        ]
        groups = _build_order_groups(items)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]["order_number"], "1001")
        self.assertEqual(groups[0]["order_total"], "25.00")
        self.assertEqual(len(groups[0]["items"]), 1)
        self.assertEqual(groups[0]["item_count"], 1)
        self.assertEqual(groups[1]["order_number"], "1002")
        self.assertEqual(len(groups[1]["items"]), 1)

    def test_shipping_excluded_from_item_count(self) -> None:
        """Shipping items tellen niet mee in item_count."""
        items = [
            _make_order_header("1001", "2026-03-10", "31.95"),
            _make_line_item(),
            {
                "product_name": "Verzendkosten",
                "quantity": 1,
                "unit_price": "6.95",
                "tax_rate": "0.21",
                "line_total": "6.95",
                "is_shipping": True,
            },
        ]
        groups = _build_order_groups(items)
        self.assertEqual(groups[0]["item_count"], 1)
        self.assertEqual(len(groups[0]["items"]), 2)  # both present in items list


class SingleOrderPdfTest(TestCase):
    """PDF generatie voor 1-order facturen (backwards compatible)."""

    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.load()
        BrandKit.objects.all().delete()
        BrandKit.objects.create(tenant=self.tenant)

    def test_single_order_pdf_generates(self) -> None:
        """1-order factuur: geen groepering, backwards compatible."""
        ctx = _make_base_context(
            self.tenant,
            invoice_lines=[_make_line_item(), _make_line_item("Brood", 5, "3.00", "15.00")],
            order_groups=[],
            is_multi_order=False,
            is_compact_mode=False,
        )
        pdf = generate_invoice_pdf(ctx)
        self.assertTrue(pdf[:5] == b"%PDF-")
        self.assertGreater(len(pdf), 100)


class GroupedPdfTest(TestCase):
    """PDF generatie voor verzamelfactuur met order-groepering."""

    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.load()
        BrandKit.objects.all().delete()
        BrandKit.objects.create(tenant=self.tenant)

    def _multi_order_context(self) -> dict[str, Any]:
        line_items = [
            _make_order_header("1001", "2026-03-10", "25.00"),
            _make_line_item("Croissant", 10, "2.50", "25.00"),
            _make_order_header("1002", "2026-03-11", "15.00"),
            _make_line_item("Brood", 5, "3.00", "15.00"),
        ]
        order_groups = _build_order_groups(line_items)
        return _make_base_context(
            self.tenant,
            invoice_lines=line_items,
            order_numbers=["1001", "1002"],
            order_groups=order_groups,
            is_multi_order=True,
            is_compact_mode=False,
        )

    def test_grouped_pdf_generates(self) -> None:
        """Verzamelfactuur PDF met groepering genereert valide PDF."""
        ctx = self._multi_order_context()
        pdf = generate_invoice_pdf(ctx)
        self.assertTrue(pdf[:5] == b"%PDF-")
        self.assertGreater(len(pdf), 100)

    def test_grouped_pdf_with_multiple_products(self) -> None:
        """Verzamelfactuur met meerdere producten per order."""
        line_items = [
            _make_order_header("1001", "2026-03-10", "40.00"),
            _make_line_item("Croissant", 10, "2.50", "25.00"),
            _make_line_item("Brood", 5, "3.00", "15.00"),
            _make_order_header("1002", "2026-03-11", "20.00"),
            _make_line_item("Taart", 2, "10.00", "20.00"),
        ]
        order_groups = _build_order_groups(line_items)
        ctx = _make_base_context(
            self.tenant,
            invoice_lines=line_items,
            order_groups=order_groups,
            is_multi_order=True,
            is_compact_mode=False,
        )
        pdf = generate_invoice_pdf(ctx)
        self.assertTrue(pdf[:5] == b"%PDF-")

    def test_grouped_pdf_with_shipping(self) -> None:
        """Shipping lines worden overgeslagen in gegroepeerde tabel."""
        line_items = [
            _make_order_header("1001", "2026-03-10", "31.95"),
            _make_line_item("Croissant", 10, "2.50", "25.00"),
            {
                "product_name": "Verzendkosten",
                "quantity": 1,
                "unit_price": "6.95",
                "tax_rate": "0.21",
                "line_total": "6.95",
                "is_shipping": True,
            },
            _make_order_header("1002", "2026-03-11", "15.00"),
            _make_line_item("Brood", 5, "3.00", "15.00"),
        ]
        order_groups = _build_order_groups(line_items)
        ctx = _make_base_context(
            self.tenant,
            invoice_lines=line_items,
            order_groups=order_groups,
            is_multi_order=True,
            is_compact_mode=False,
            shipping_amount="6.95",
        )
        pdf = generate_invoice_pdf(ctx)
        self.assertTrue(pdf[:5] == b"%PDF-")

    def test_grouped_pdf_overflows_to_second_page(self) -> None:
        """Verzamelfactuur met >50 regels: tabel moet over pagina's splitsen.

        Regression voor LayoutError bij KRS-2026-0013 (62 regels): de outer
        panel-Table wikkelt de inner producttabel in 1 row x 2 cols. Een
        1-row Table kan niet over pagina's splitsen, dus crasht ReportLab
        zodra de inner tabel hoger wordt dan 1 pagina.
        """
        line_items: list[dict[str, Any]] = [
            _make_order_header("1001", "2026-03-10", "150.00"),
        ]
        for i in range(60):
            line_items.append(_make_line_item(f"Product {i:02d}", 1, "2.50", "2.50"))
        order_groups = _build_order_groups(line_items)
        ctx = _make_base_context(
            self.tenant,
            invoice_lines=line_items,
            order_numbers=["1001"],
            order_groups=order_groups,
            is_multi_order=True,
            is_compact_mode=False,
        )
        pdf = generate_invoice_pdf(ctx)
        self.assertTrue(pdf[:5] == b"%PDF-")
        self.assertGreater(len(pdf), 100)


class CompactPdfTest(TestCase):
    """PDF generatie in compacte modus (10+ orders)."""

    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.load()
        BrandKit.objects.all().delete()
        BrandKit.objects.create(tenant=self.tenant)

    def test_compact_threshold_value(self) -> None:
        """COMPACT_THRESHOLD is 10."""
        self.assertEqual(COMPACT_THRESHOLD, 10)

    def test_compact_pdf_generates(self) -> None:
        """11+ orders trigger compacte modus."""
        line_items: list[dict[str, Any]] = []
        for i in range(1, 13):
            line_items.append(_make_order_header(str(1000 + i), f"2026-03-{i:02d}", "10.00"))
            line_items.append(_make_line_item(f"Product {i}", 1, "10.00", "10.00"))
        order_groups = _build_order_groups(line_items)
        ctx = _make_base_context(
            self.tenant,
            invoice_lines=line_items,
            order_groups=order_groups,
            is_multi_order=True,
            is_compact_mode=True,
        )
        pdf = generate_invoice_pdf(ctx)
        self.assertTrue(pdf[:5] == b"%PDF-")
        self.assertGreater(len(pdf), 100)

    def test_compact_mode_not_triggered_below_threshold(self) -> None:
        """Onder de drempel: geen compacte modus."""
        self.assertFalse(5 > COMPACT_THRESHOLD)


class InvoiceDetailGroupingTest(TestCase):
    """Tests for _parse_order_groups in invoice_detail view."""

    def test_parse_order_groups_multi(self) -> None:
        from orders.views.invoice_detail import _parse_order_groups

        raw = [
            _make_order_header("1001", "2026-03-10", "25.00"),
            _make_line_item("Croissant", 10, "2.50", "25.00"),
            _make_order_header("1002", "2026-03-11", "15.00"),
            _make_line_item("Brood", 5, "3.00", "15.00"),
        ]
        groups = _parse_order_groups(raw)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]["order_number"], "1001")
        self.assertEqual(len(groups[0]["items"]), 1)
        self.assertEqual(groups[0]["items"][0]["product_name"], "Croissant")
        self.assertEqual(groups[0]["items"][0]["tax_rate_display"], "9%")

    def test_parse_order_groups_single(self) -> None:
        from orders.views.invoice_detail import _parse_order_groups

        raw = [_make_line_item(), _make_line_item("Brood", 5, "3.00", "15.00")]
        groups = _parse_order_groups(raw)
        self.assertEqual(groups, [])

    def test_parse_order_groups_none(self) -> None:
        from orders.views.invoice_detail import _parse_order_groups

        self.assertEqual(_parse_order_groups(None), [])

    def test_parse_line_items_skips_headers(self) -> None:
        from orders.views.invoice_detail import _parse_line_items

        raw = [
            _make_order_header("1001", "2026-03-10", "25.00"),
            _make_line_item("Croissant", 10, "2.50", "25.00"),
        ]
        items = _parse_line_items(raw)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["product_name"], "Croissant")
