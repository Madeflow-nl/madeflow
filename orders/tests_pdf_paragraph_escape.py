"""R4-regressietests: klantvelden mogen ReportLab-Paragraph-markup niet breken.

Zonder escaping interpreteert ``Paragraph()`` een klantnaam als
``Jan <b>Bakker`` als (kapotte) para-XML, wat de hele PDF-generatie laat
crashen (`ValueError: Parse error`) - bij een batch pakbonnen dus voor de
hele dag. Een opmerking met ``<img src="http://interne-host/...">`` laat
ReportLab daadwerkelijk een HTTP-GET doen (SSRF) of een lokaal bestand lezen.

Zie ``docs/audit/REDTEAM_2026-08-19.md`` R4. Dekt:
- (a) klantnaam/telefoon/bedrijf/opmerkingen met markup renderen pakbon EN
  factuur (classic + flow) zonder crash, en de tekst komt geescaped terug.
- (b) een batch met één vergiftigde order rendert nog steeds alle pakbonnen.
- (c) SSRF-vangnet: een `<img src="http://...">` in opmerkingen doet geen
  echte fetch (noch via de escaping, noch via het `orders.apps` vangnet).
- (d) regressie: gewone namen/adressen/meerregelige opmerkingen renderen nog
  steeds (geen crash, tekst aanwezig, `<br/>`-regeleindes blijven werken).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any
from unittest.mock import patch

from django.core.cache import cache
from django.test import RequestFactory, TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.packing_slip_context import build_packing_slip_context
from orders.pdf.dispatcher import generate_packing_slip_pdf as dispatch_packing_slip_pdf
from orders.pdf.invoice_reportlab import generate_invoice_pdf
from orders.pdf.invoice_reportlab_v2 import generate_invoice_pdf_flow
from orders.pdf.packing_slip_reportlab import generate_packing_slip_pdf_classic
from orders.pdf.packing_slip_reportlab_v2 import generate_packing_slip_pdf_flow
from orders.tests_invoice_pdf import _make_invoice_context
from products.models import Product

# Payload die zonder escaping een Parse error geeft (unclosed <b> tag).
MALICIOUS_NAME = "Jan <b>Bakker"
# Payload die zonder escaping + zonder trustedSchemes-vangnet een echte
# HTTP-GET doet (blinde SSRF) - poort 9 (discard) op localhost.
MALICIOUS_NOTES = (
    "Bel aub voor levering.\n"
    "<img src='http://127.0.0.1:9/x.png' width='10' height='10'/>"
    "<font size=200>groot</font>"
)


def _pdf_text(pdf_bytes: bytes) -> str:
    """Extract readable text from PDF bytes (zelfde helper als tests_packing_slip_header.py)."""
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(pdf_bytes))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def _norm(s: str) -> str:
    return "".join((s or "").lower().split())


class PackingSlipEscapeTests(MadeFlowTestCase):
    """Klantnaam/telefoon/bedrijf/opmerkingen met markup mogen de pakbon niet breken."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(name="Winkel <b>Centrum", tenant=self.tenant)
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
            fulfilment_type="pickup",
            total=Decimal("10.00"),
            billing_name=MALICIOUS_NAME,
            billing_phone="<font size=999>0612345678</font>",
            billing_company="Bakker & Zn <script>",
            notes=MALICIOUS_NOTES,
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
        )

    def _context(self) -> dict[str, Any]:
        return build_packing_slip_context(
            order=self.order,
            order_lines=list(self.order.lines.all()),
            pakbon_number="1001",
            pickup_date=self.order.pickup_date,
            notes=self.order.notes,
            total_quantity=2,
            total_amount=Decimal("10.00"),
        )

    def test_classic_renders_without_crash(self) -> None:
        pdf_bytes = generate_packing_slip_pdf_classic(self._context())
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        text = _pdf_text(pdf_bytes)
        norm = _norm(text)
        # Payload komt letterlijk terug als tekst (geescaped, dus NIET als
        # markup geinterpreteerd) - "Jan Bakker" met de rauwe '<b>' erin.
        self.assertIn(_norm("Jan <b>Bakker"), norm)
        self.assertIn(_norm("Bakker & Zn"), norm)

    def test_flow_renders_without_crash(self) -> None:
        pdf_bytes = generate_packing_slip_pdf_flow(self._context())
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        text = _pdf_text(pdf_bytes)
        norm = _norm(text)
        self.assertIn(_norm("Jan <b>Bakker"), norm)

    def test_dispatcher_classic_and_flow_both_survive(self) -> None:
        for layout in ("classic", "flow"):
            with self.subTest(layout=layout):
                pdf_bytes = dispatch_packing_slip_pdf(self._context(), layout=layout)
                self.assertTrue(pdf_bytes.startswith(b"%PDF-"))

    def test_pickup_location_name_with_markup_survives(self) -> None:
        """Afhaalpunt-naam (backoffice-beheerd) met markup breekt de pakbon niet."""
        pdf_bytes = generate_packing_slip_pdf_classic(self._context())
        text = _pdf_text(pdf_bytes)
        self.assertIn(_norm("Winkel <b>Centrum"), _norm(text))

    def test_ssrf_img_in_notes_does_not_fetch(self) -> None:
        """Een <img src="http://..."> in opmerkingen doet geen HTTP-fetch."""
        with patch("reportlab.lib.utils.rlUrlRead") as mock_fetch:
            pdf_bytes = generate_packing_slip_pdf_classic(self._context())
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        mock_fetch.assert_not_called()

    def test_normal_multiline_notes_still_render(self) -> None:
        """Regressie: gewone (niet-kwaadaardige) meerregelige notes renderen nog."""
        self.order.notes = "Graag voor 10 uur bezorgen.\nAchterom, niet aanbellen."
        self.order.billing_name = "Jan Bakker"
        self.order.billing_company = "Bakker & Zn"
        self.order.save()
        pdf_bytes = generate_packing_slip_pdf_classic(self._context())
        text = _pdf_text(pdf_bytes)
        norm = _norm(text)
        self.assertIn(_norm("Graag voor 10 uur bezorgen"), norm)
        self.assertIn(_norm("Achterom, niet aanbellen"), norm)
        self.assertIn(_norm("Jan Bakker"), norm)
        self.assertIn(_norm("Bakker & Zn"), norm)


class PackingSlipBatchEscapeTests(MadeFlowTestCase):
    """Eén vergiftigde order in een batch mag de rest niet meeslepen (R4)."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Brood", tenant=self.tenant, vat_category=self.vat_laag
        )
        self.orders = []
        for i in range(3):
            order = Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="processing",
                order_date=timezone.now(),
                pickup_date=date.today(),
                pickup_location=self.location,
                fulfilment_type="pickup",
                total=Decimal("5.00"),
                # De middelste order is vergiftigd; zonder de R4-fix zou dat
                # de hele batch laten crashen.
                billing_name=MALICIOUS_NAME if i == 1 else f"Klant {i}",
                notes=MALICIOUS_NOTES if i == 1 else "",
            )
            OrderLine.objects.create(
                order=order,
                product=self.product,
                quantity=1,
                unit_price=Decimal("5.00"),
                total_price=Decimal("5.00"),
            )
            self.orders.append(order)

    def test_batch_with_one_poisoned_order_renders_all(self) -> None:
        from orders.views.pdf_views import batch_packing_slips

        order_ids = ",".join(str(o.id) for o in self.orders)
        rf = RequestFactory()
        request = rf.get(f"/orders/packing-slips/batch/?order_ids={order_ids}")
        request.user = self.user
        request.tenant = self.tenant  # type: ignore[attr-defined]

        unwrapped = batch_packing_slips
        while hasattr(unwrapped, "__wrapped__"):
            unwrapped = unwrapped.__wrapped__
        response = unwrapped(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF-"))


class InvoiceEscapeTests(TestCase):
    """Klant- en factuurvelden met markup mogen de factuur-PDF niet breken."""

    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.load()
        BrandKit.objects.all().delete()
        BrandKit.objects.create(tenant=self.tenant)
        self.context = _make_invoice_context(
            tenant=self.tenant,
            tenant_name="Bakkerij <b>Test",
            recipient_company="Klant BV <img src='http://127.0.0.1:9/x.png'/>",
            recipient_person=MALICIOUS_NAME,
            recipient_phone="<font size=999>06-12345678</font>",
            recipient_address_lines=["Klantstraat <b>5", "5678 CD Rotterdam"],
        )

    def test_classic_renders_without_crash(self) -> None:
        pdf_bytes = generate_invoice_pdf(self.context)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        text = _pdf_text(pdf_bytes)
        norm = _norm(text)
        self.assertIn(_norm("Jan <b>Bakker"), norm)
        self.assertIn(_norm("Bakkerij <b>Test"), norm)

    def test_flow_renders_without_crash(self) -> None:
        pdf_bytes = generate_invoice_pdf_flow(self.context)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        text = _pdf_text(pdf_bytes)
        norm = _norm(text)
        self.assertIn(_norm("Jan <b>Bakker"), norm)

    def test_ssrf_img_in_recipient_company_does_not_fetch(self) -> None:
        with patch("reportlab.lib.utils.rlUrlRead") as mock_fetch:
            pdf_bytes_classic = generate_invoice_pdf(self.context)
            pdf_bytes_flow = generate_invoice_pdf_flow(self.context)
        self.assertTrue(pdf_bytes_classic.startswith(b"%PDF-"))
        self.assertTrue(pdf_bytes_flow.startswith(b"%PDF-"))
        mock_fetch.assert_not_called()

    def test_credit_note_correction_reason_with_markup_survives(self) -> None:
        self.context["is_credit_note"] = True
        self.context["correction_reason"] = "Verkeerd <b>bedrag</b> berekend"
        self.context["credit_for_number"] = "TST-2026-000"
        pdf_bytes = generate_invoice_pdf(self.context)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        text = _pdf_text(pdf_bytes)
        self.assertIn(_norm("Verkeerd <b>bedrag</b> berekend"), _norm(text))

    def test_free_line_product_name_with_markup_survives(self) -> None:
        """Vrije-regel-omschrijving (staff, `orders/services/free_line.py`) met markup."""
        self.context["invoice_lines"].append(
            {
                "product_name": "Taart op maat <b>ivm bruiloft",
                "quantity": 1,
                "unit_price": "25.00",
                "tax_rate": "0.09",
                "line_total": "25.00",
                "is_shipping": False,
            }
        )
        pdf_bytes = generate_invoice_pdf(self.context)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        text = _pdf_text(pdf_bytes)
        self.assertIn(_norm("Taart op maat <b>ivm bruiloft"), _norm(text))

    def test_normal_recipient_fields_still_render(self) -> None:
        """Regressie: gewone klantnaam/adres renderen nog gewoon."""
        ctx = _make_invoice_context(tenant=self.tenant)
        pdf_bytes = generate_invoice_pdf(ctx)
        text = _pdf_text(pdf_bytes)
        norm = _norm(text)
        self.assertIn(_norm("Klant BV"), norm)
        self.assertIn(_norm("Jan Jansen"), norm)
        self.assertIn(_norm("Klantstraat 5"), norm)
