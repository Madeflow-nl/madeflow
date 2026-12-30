"""Regression tests for packing slip PDF multi-page rendering.

Bewijst dat een pakbon met veel regels precies EEN totals-rij rendert (met de
correcte order-totale BTW), niet per pagina herhaald. Dit dekt de bug uit
pakbon-KRS-2026-0007 (45 regels, 6 pagina's) waarbij chunk-pre-paginering en
een niet-splitsbare wrapper-Table samen zorgden voor herhaalde totaalrijen met
per-pagina BTW (€14.26, €49.14, €0.57) en lege pagina's.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any

from django.utils import timezone
from pypdf import PdfReader

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.packing_slip_context import build_packing_slip_context
from orders.pdf.packing_slip_reportlab import generate_packing_slip_pdf_classic
from products.models import Product


def _pdf_text(pdf_bytes: bytes) -> str:
    reader = PdfReader(BytesIO(pdf_bytes))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def _pdf_page_count(pdf_bytes: bytes) -> int:
    return len(PdfReader(BytesIO(pdf_bytes)).pages)


class PackingSlipMultiPagePdfTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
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
            total=Decimal("450.00"),
        )
        for _ in range(45):
            OrderLine.objects.create(
                order=self.order,
                product=self.product,
                quantity=2,
                unit_price=Decimal("5.00"),
                total_price=Decimal("10.00"),
                total_tax=Decimal("0.90"),
                tax_rate=Decimal("0.09"),
            )

    def _build_ctx(self) -> dict[str, Any]:
        order_lines = list(self.order.lines.all())
        total_quantity = sum(line.quantity for line in order_lines)
        total_amount = sum((line.total_price for line in order_lines), Decimal("0.00"))
        ctx = build_packing_slip_context(
            order=self.order,
            order_lines=order_lines,
            pakbon_number="TEST-001",
            pickup_date=self.order.pickup_date,
            notes="",
            total_quantity=total_quantity,
            total_amount=total_amount,
        )
        ctx["packbon_show_prices"] = True
        return ctx

    def test_45_lines_renders_single_totals_row(self) -> None:
        ctx = self._build_ctx()
        pdf = generate_packing_slip_pdf_classic(ctx, paper_size="A5")
        text = _pdf_text(pdf)
        normalized = re.sub(r"\s+", " ", text)
        occurrences = normalized.count("incl.")
        self.assertEqual(
            occurrences,
            1,
            f"Verwacht precies 1 totals-rij (markering 'incl.'), vond {occurrences}.\n"
            f"PDF-text (start): {normalized[:600]!r}",
        )

    def test_45_lines_btw_is_full_order_sum(self) -> None:
        ctx = self._build_ctx()
        pdf = generate_packing_slip_pdf_classic(ctx, paper_size="A5")
        text = _pdf_text(pdf)
        normalized = re.sub(r"\s+", "", text)
        self.assertIn(
            "40.50",
            normalized,
            f"Order-totale BTW (45 * 0.90 = 40.50) moet in PDF staan. "
            f"PDF-text (start): {normalized[:600]!r}",
        )

    def test_45_lines_overflows_to_multiple_pages(self) -> None:
        ctx = self._build_ctx()
        pdf = generate_packing_slip_pdf_classic(ctx, paper_size="A5")
        self.assertGreater(
            _pdf_page_count(pdf),
            1,
            "45 regels op A5 horen over meerdere pagina's te splitsen via repeatRows=1.",
        )
