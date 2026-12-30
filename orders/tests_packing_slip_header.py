"""Tests for dynamic packing slip header (Tenant + BrandKit fields)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.test import override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.packing_slip_context import build_packing_slip_context
from products.models import Product


def _pdf_text(pdf_bytes: bytes) -> str:
    """Extract readable text from PDF bytes."""
    from io import BytesIO

    from pypdf import PdfReader

    reader = PdfReader(BytesIO(pdf_bytes))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def _norm(s: str) -> str:
    """Normalize string for PDF text comparison."""
    return "".join((s or "").lower().split())


@override_settings(BRANDKIT_ENABLED=True)
class PackingSlipHeaderContextTests(MadeFlowTestCase):
    """Tests that build_packing_slip_context produces correct header fields."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.company_name = "Bakkerij De Korenschoof"
        self.tenant.company_address = "Molenstraat 1"
        self.tenant.company_postcode = "1234 AB"
        self.tenant.company_city = "Voorbeelddorp"
        self.tenant.company_phone = "0516-123456"
        self.tenant.notification_email = "info@example.com"
        self.tenant.save()

        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Brood", tenant=self.tenant, vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=date.today(),
            pickup_location=self.location,
            total=Decimal("10.00"),
        )
        self.order_line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
        )

    def _build_context(self) -> dict[str, Any]:
        return build_packing_slip_context(
            order=self.order,
            order_lines=list(self.order.lines.all()),
            pakbon_number="1001",
            pickup_date=self.order.pickup_date,
            notes="",
            total_quantity=2,
            total_amount=Decimal("10.00"),
        )

    def test_full_tenant_fields_in_company_block(self) -> None:
        """With full tenant fields, company block contains all lines."""
        ctx = self._build_context()
        block = ctx["packbon_company_block"]
        assert block is not None
        self.assertIn("Bakkerij De Korenschoof", block)
        self.assertIn("Molenstraat 1", block)
        self.assertIn("1234 AB Voorbeelddorp", block)
        self.assertIn("Tel: 0516-123456", block)
        self.assertIn("Email: info@example.com", block)

    def test_empty_address_skipped(self) -> None:
        """Empty company_address produces no empty line in company block."""
        self.tenant.company_address = ""
        self.tenant.save()
        ctx = self._build_context()
        block = ctx["packbon_company_block"]
        assert block is not None
        lines = block.split("\n")
        self.assertTrue(all(line.strip() for line in lines), "No empty lines expected")
        self.assertNotIn("\n\n", block)

    def test_header_text_2_from_brandkit(self) -> None:
        """packbon_header_text_2 is passed through from BrandKit."""
        kit = BrandKit.load(tenant=self.tenant)
        kit.packbon_header_text_2 = "Alle bedragen zijn incl. BTW."
        kit.save()
        ctx = self._build_context()
        self.assertEqual(ctx["packbon_header_text_2"], "Alle bedragen zijn incl. BTW.")

    def test_empty_header_text_2(self) -> None:
        """Empty packbon_header_text_2 results in empty string."""
        kit = BrandKit.load(tenant=self.tenant)
        kit.packbon_header_text_2 = ""
        kit.save()
        ctx = self._build_context()
        self.assertEqual(ctx["packbon_header_text_2"], "")

    @override_settings(BRANDKIT_ENABLED=False)
    def test_header_text_2_empty_when_brandkit_disabled(self) -> None:
        """When BrandKit is disabled, header_text_2 is empty."""
        ctx = self._build_context()
        self.assertEqual(ctx["packbon_header_text_2"], "")


@override_settings(BRANDKIT_ENABLED=True)
class PackingSlipHeaderPDFTests(MadeFlowTestCase):
    """Tests that the generated PDF reflects dynamic header content."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.company_name = "Bakkerij De Korenschoof"
        self.tenant.company_address = "Molenstraat 1"
        self.tenant.company_postcode = "1234 AB"
        self.tenant.company_city = "Voorbeelddorp"
        self.tenant.company_phone = "0516-123456"
        self.tenant.notification_email = "info@example.com"
        self.tenant.save()

        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Brood", tenant=self.tenant, vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=date.today(),
            pickup_location=self.location,
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
        )

    def _generate_pdf(self) -> bytes:
        from orders.pdf.packing_slip_reportlab import generate_packing_slip_pdf_reportlab

        ctx = build_packing_slip_context(
            order=self.order,
            order_lines=list(self.order.lines.all()),
            pakbon_number="1001",
            pickup_date=self.order.pickup_date,
            notes="",
            total_quantity=2,
            total_amount=Decimal("10.00"),
        )
        return generate_packing_slip_pdf_reportlab(ctx)

    def test_pdf_shows_tenant_company_fields(self) -> None:
        """PDF contains tenant company name and address."""
        pdf_bytes = self._generate_pdf()
        text = _pdf_text(pdf_bytes)
        norm = _norm(text)
        self.assertIn(_norm("Bakkerij De Korenschoof"), norm)
        self.assertIn(_norm("Molenstraat 1"), norm)
        self.assertIn(_norm("Voorbeelddorp"), norm)

    def test_pdf_header_text_shown_when_filled(self) -> None:
        """Filled header_text_1 appears in the PDF."""
        kit = BrandKit.load(tenant=self.tenant)
        kit.packbon_footer_text = "Biologisch gecertificeerd door SKAL"
        kit.save()
        pdf_bytes = self._generate_pdf()
        text = _pdf_text(pdf_bytes)
        norm = _norm(text)
        self.assertIn(_norm("Biologisch gecertificeerd door SKAL"), norm)

    def test_pdf_no_right_block_when_both_empty(self) -> None:
        """No right header block when both texts are empty."""
        kit = BrandKit.load(tenant=self.tenant)
        kit.packbon_footer_text = ""
        kit.packbon_header_text_2 = ""
        kit.save()
        pdf_bytes = self._generate_pdf()
        text = _pdf_text(pdf_bytes)
        norm = _norm(text)
        # Specific header content should not appear
        self.assertNotIn(_norm("SKAL"), norm)
        self.assertNotIn(_norm("gecertificeerd"), norm)

    def test_pdf_only_header_text_2_shown(self) -> None:
        """When only header_text_2 is filled, only that appears."""
        kit = BrandKit.load(tenant=self.tenant)
        kit.packbon_footer_text = ""
        kit.packbon_header_text_2 = "Alle bedragen zijn incl. BTW."
        kit.save()
        pdf_bytes = self._generate_pdf()
        text = _pdf_text(pdf_bytes)
        norm = _norm(text)
        self.assertIn(_norm("Alle bedragen zijn incl. BTW"), norm)


@override_settings(BRANDKIT_ENABLED=True)
class PackingSlipLogoGrootTests(PackingSlipHeaderPDFTests):
    """BrandKit.packbon_logo_groot: logo op een eigen, brede rij bovenaan."""

    def setUp(self) -> None:
        super().setUp()
        import os
        import tempfile

        from PIL import Image as PILImage

        fd, self.logo_path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        PILImage.new("RGB", (400, 100), "green").save(self.logo_path)
        self.addCleanup(os.remove, self.logo_path)

    def _context(self, groot: bool) -> dict[str, Any]:
        kit = BrandKit.load(tenant=self.tenant)
        kit.packbon_logo_groot = groot
        kit.save()
        ctx = build_packing_slip_context(
            order=self.order,
            order_lines=list(self.order.lines.all()),
            pakbon_number="1001",
            pickup_date=self.order.pickup_date,
            notes="",
            total_quantity=2,
            total_amount=Decimal("10.00"),
        )
        ctx["packbon_logo_path"] = self.logo_path
        return ctx

    def _logo_width(self, groot: bool) -> float:
        from reportlab.platypus import Image, Table

        from orders.pdf.shared import (
            A5_WIDTH,
            MARGIN_LEFT,
            MARGIN_RIGHT,
            build_header_table,
            load_colors,
        )

        width = A5_WIDTH - MARGIN_LEFT - MARGIN_RIGHT
        table = build_header_table(self._context(groot), width, load_colors(tenant=self.tenant))
        first = table._cellvalues[0]
        cells = first[0]._cellvalues[0] if isinstance(first[0], Table) else first
        img = next(cell for cell in cells if isinstance(cell, Image))
        return float(img.drawWidth)

    def test_context_default_uit(self) -> None:
        ctx = build_packing_slip_context(
            order=self.order,
            order_lines=list(self.order.lines.all()),
            pakbon_number="1001",
            pickup_date=self.order.pickup_date,
            notes="",
            total_quantity=2,
            total_amount=Decimal("10.00"),
        )
        self.assertFalse(ctx["packbon_logo_groot"])

    def test_context_volgt_brandkit(self) -> None:
        self.assertTrue(self._context(groot=True)["packbon_logo_groot"])

    def test_logo_groot_is_veel_breder(self) -> None:
        klein = self._logo_width(groot=False)
        groot = self._logo_width(groot=True)
        self.assertGreater(groot, klein * 3)

    def test_pdf_met_logo_groot_toont_bedrijfsblok(self) -> None:
        from orders.pdf.packing_slip_reportlab_v2 import generate_packing_slip_pdf_flow

        pdf_bytes = generate_packing_slip_pdf_flow(self._context(groot=True))
        norm = _norm(_pdf_text(pdf_bytes))
        self.assertIn(_norm("Bakkerij De Korenschoof"), norm)
        self.assertIn(_norm("PAKBON"), norm.replace("\xa0", ""))
