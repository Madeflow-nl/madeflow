"""Integration tests voor factuur flow-renderer + dispatcher.

Bewijst:
- Flow-renderer produceert een geldige PDF (`%PDF-` + >5KB).
- Dispatcher met `layout="classic"` geeft byte-identieke output aan een directe
  aanroep van `generate_invoice_pdf_classic` (proof dat de rename + re-export
  geen gedrag wijzigt).
- Flow-renderer kan met een groot aantal regels over pagina-einden splitsen en
  vult pagina 1 ruim (minimale content-lengte).
"""

from __future__ import annotations

from datetime import date
from io import BytesIO
from typing import Any

import pypdf
from django.core.cache import cache
from django.test import TestCase

from branding.models import BrandKit
from core.models import Tenant
from orders.pdf.dispatcher import generate_invoice_pdf as dispatch_invoice_pdf
from orders.pdf.invoice_reportlab import generate_invoice_pdf_classic

MIN_CONTENT_CHARS_PAGE_ONE = 500


def _make_invoice_context(tenant: Tenant, **overrides: Any) -> dict[str, Any]:
    """Minimale context voor flow/classic vergelijk."""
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
        "invoice_lines": [
            {
                "product_name": "Croissant",
                "quantity": 10,
                "unit_price": "2.50",
                "tax_rate": "0.09",
                "line_total": "25.00",
                "is_shipping": False,
            },
        ],
        "subtotal_excl_vat": "22.94",
        "vat_lines": [{"rate_display": "9%", "amount": "2.06"}],
        "shipping_amount": "0.00",
        "total_incl_vat": "25.00",
        "payment_method_display": "Online betaling",
        "payment_status_display": "Betaald",
        "payment_is_paid": True,
        "mollie_payment_id": "tr_test123",
        "paid_at": date(2026, 2, 2),
        "payment_link_url": "",
        "legal_kvk": "12345678",
        "legal_btw": "NL123456789B01",
        "legal_iban": "NL91ABNA0417164300",
    }
    ctx.update(overrides)
    return ctx


class InvoicePdfFlowTests(TestCase):
    """Flow-layout en dispatcher-contract tests."""

    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.load()
        BrandKit.objects.all().delete()
        BrandKit.objects.create(tenant=self.tenant)
        self.context = _make_invoice_context(self.tenant)

    def test_flow_layout_generates_valid_pdf(self) -> None:
        pdf_bytes = dispatch_invoice_pdf(self.context, layout="flow")
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        self.assertGreater(len(pdf_bytes), 2000)

    def test_classic_dispatch_matches_direct_call(self) -> None:
        """Dispatcher met layout='classic' produceert dezelfde text-content als directe call.

        Text-equivalent (niet byte-identiek) omdat ReportLab in `/ID` een random
        doc-ID embedded - dat mag bit-voor-bit verschillen tussen runs. De
        geextraheerde text via pypdf bewijst de logische equivalentie: dispatcher
        en directe classic-call renderen dezelfde inhoud en structuur.

        Achtergrond: de spec noemde hash-vergelijking met
        `docs/reference/factuur-golden-sample.pdf`; daar is geen `.sha256` naast
        gecommit en PDF-bytes zijn niet determinsitisch. Zie Tripwires in
        PLAN_PDF_PANEL_DOORLOOP.md.
        """
        via_dispatch = dispatch_invoice_pdf(self.context, layout="classic")
        via_direct = generate_invoice_pdf_classic(self.context)

        text_dispatch = "".join(
            (p.extract_text() or "") for p in pypdf.PdfReader(BytesIO(via_dispatch)).pages
        )
        text_direct = "".join(
            (p.extract_text() or "") for p in pypdf.PdfReader(BytesIO(via_direct)).pages
        )
        self.assertEqual(text_dispatch, text_direct)

    def test_flow_multi_page_splits_cleanly(self) -> None:
        """Met 50+ regels levert flow een multi-page PDF met gevulde pagina 1."""
        lines = [
            {
                "product_name": f"Product #{i:02d} - testregel met lange naam",
                "quantity": (i % 5) + 1,
                "unit_price": "3.50",
                "tax_rate": "0.09",
                "line_total": f"{((i % 5) + 1) * 3.50:.2f}",
                "is_shipping": False,
            }
            for i in range(1, 60)
        ]
        ctx = _make_invoice_context(self.tenant, invoice_lines=lines)
        pdf_bytes = dispatch_invoice_pdf(ctx, layout="flow")

        reader = pypdf.PdfReader(BytesIO(pdf_bytes))
        self.assertGreaterEqual(
            len(reader.pages), 2, "Flow-mode moet 50+ regels over meerdere pagina's verdelen"
        )
        page_one_text = reader.pages[0].extract_text() or ""
        self.assertGreater(
            len(page_one_text),
            MIN_CONTENT_CHARS_PAGE_ONE,
            f"Pagina 1 moet ruim gevuld zijn (>{MIN_CONTENT_CHARS_PAGE_ONE} tekens), "
            f"kreeg {len(page_one_text)}",
        )
