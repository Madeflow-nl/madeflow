"""COMMIT_3: bon / factuur / mail / pakbon / receipt tonen een vrije regel als
line_description (en crashen niet).

Bouwt één order met een product-loze regel (op modelniveau, want create_order kan
ze nog niet - dat is COMMIT_5) en stuurt 'm door elk render-pad. Dekt de drie
gewijzigde templates (confirmation/quickview/_scripts_block) én de vier Python-
builders die COMMIT_2 miste (mail-regels, receipt, pakbon-PDF ×2).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO

import pypdf
from django.template.loader import render_to_string
from django.test import override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.test_base import MadeFlowTestCase
from notifications.context.order_lifecycle import build_order_confirmation_context
from orders.models import Order, OrderLine, PickupLocation
from orders.packing_slip_context import build_packing_slip_context
from orders.pdf.dispatcher import generate_packing_slip_pdf as dispatch_packing_slip_pdf
from orders.services.receipt import build_receipt_context

FREE_LABEL = "Statiegeld"


class FreeLineRenderPathsTests(MadeFlowTestCase):
    """Een order met één vrije regel rendert overal met het label, zonder crash."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="9200",
            status="processing",
            order_date=timezone.now(),
            pickup_date=date(2026, 6, 15),
            pickup_location=self.location,
            total=Decimal("2.50"),
        )
        self.free_line = OrderLine.objects.create(
            order=self.order,
            product=None,
            quantity=1,
            unit_price=Decimal("2.293578"),
            unit_price_incl=Decimal("2.50"),
            total_price=Decimal("2.29"),
            total_tax=Decimal("0.21"),
            tax_rate=Decimal("0.0900"),
            line_description=FREE_LABEL,
            ledger_category="8001",
        )

    def _extract_pdf_text(self, pdf_bytes: bytes) -> str:
        reader = pypdf.PdfReader(BytesIO(pdf_bytes))
        return "\n".join((p.extract_text() or "") for p in reader.pages)

    # --- Gewijzigde templates ---

    def test_quickview_shows_label(self) -> None:
        """orders/partials/quickview.html toont line_description voor een vrije regel."""
        html = render_to_string("orders/partials/quickview.html", {"order": self.order})
        self.assertIn(FREE_LABEL, html)

    def test_order_detail_json_is_valid_and_shows_label(self) -> None:
        """order-detail (_scripts_block): productId null + productName=label, geen JSON-break."""
        response = self.client.get(f"/orders/{self.order.id}/")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn(f'"productName": "{FREE_LABEL}"', body)
        self.assertIn('"productId": null', body)

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_webshop_confirmation_shows_label(self) -> None:
        """webshop/confirmation.html (de bon) toont de vrije regel als label."""
        # Publieke shop-view: tenant wordt op host geresolved (anders 404).
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.domain_verified = True
        self.tenant.save(update_fields=["domain", "domain_verified"])
        TenantRoutingMiddleware.invalidate_cache()
        response = self.client.get(
            f"/bevestiging/{self.order.tracking_token}/", HTTP_HOST="testbakkerij.nl"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(FREE_LABEL, response.content.decode())

    # --- Python-builders die COMMIT_2 miste ---

    def test_confirmation_email_lines_show_label(self) -> None:
        """Bevestigingsmail-context: de regel toont line_description als product_name."""
        context = build_order_confirmation_context(self.order)
        names = [ln["product_name"] for ln in context["order_lines"]]
        self.assertIn(FREE_LABEL, names)

    def test_receipt_lines_show_label(self) -> None:
        """Kassa-receipt-context: de regel toont line_description als name."""
        context = build_receipt_context(self.order)
        names = [ln["name"] for ln in context["lines"]]
        self.assertIn(FREE_LABEL, names)

    def test_packing_slip_pdf_shows_label(self) -> None:
        """Pakbon-PDF rendert zonder crash en toont line_description (flow=v2 én classic)."""
        lines = list(self.order.lines.all())
        context = build_packing_slip_context(
            order=self.order,
            order_lines=lines,
            pakbon_number="1001",
            pickup_date=self.order.pickup_date,
            notes="",
            total_quantity=sum(line.quantity or 0 for line in lines),
            total_amount=Decimal("2.50"),
        )
        # flow (default) = packing_slip_reportlab_v2; classic = packing_slip_reportlab.
        for layout in ("flow", "classic"):
            pdf_bytes = dispatch_packing_slip_pdf(context, layout=layout)
            self.assertTrue(pdf_bytes.startswith(b"%PDF-"), layout)
            self.assertIn(FREE_LABEL, self._extract_pdf_text(pdf_bytes), layout)
