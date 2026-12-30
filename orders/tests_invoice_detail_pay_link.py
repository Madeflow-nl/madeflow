"""De kopieer-betaallink-knop op de factuurdetailpagina (COMMIT_8).

De knop bestaat voor de "klant is de mail kwijt"-casus. Hij verschijnt
server-side alleen als er echt iets te betalen valt; niet met JavaScript
wegstoppen, want dan staat de link nog wel in de HTML.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.test_base import TwoTenantTestCase
from orders.models import Invoice
from orders.services.invoice_pay_page import build_invoice_pay_url


class InvoiceDetailPayLinkTests(TwoTenantTestCase):
    """Context-key pay_page_url stuurt de knop."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "bestellen.testbakker.nl"
        self.tenant.save(update_fields=["domain"])

    def _invoice(self, number: str = "MF-2026-0800", **kwargs: Any) -> Invoice:
        vandaag = date(2026, 7, 1)
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=vandaag,
            due_date=vandaag + timedelta(days=14),
            total_excl_vat=Decimal("87.50"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("87.50"),
            sent_at=None,
            **kwargs,
        )

    def _context_url(self, invoice: Invoice) -> str:
        response = self.client.get(reverse("orders:invoice_detail", args=[invoice.pk]))
        self.assertEqual(response.status_code, 200)
        return str(response.context["pay_page_url"])

    def test_totalen_boven_duizend_via_het_filter_bedrag(self) -> None:
        # NL-13c: nl met duizendpunt, en in de taal van de medewerker.
        invoice = self._invoice(number="MF-2026-0810")
        Invoice.objects.filter(pk=invoice.pk).update(
            total_excl_vat=Decimal("1035.37"), total_incl_vat=Decimal("1128.55")
        )
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        verwacht = {"nl": ("€ 1.035,37", "€ 1.128,55"), "en": ("€1,035.37", "€1,128.55")}
        for taal, teksten in verwacht.items():
            self.staff.language_preference = taal
            self.staff.save(update_fields=["language_preference"])
            response = self.client.get(reverse("orders:invoice_detail", args=[invoice.pk]))
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertContains(response, f"<span>{tekst}</span>")

    def test_openstaande_factuur_krijgt_betaallink(self) -> None:
        invoice = self._invoice()

        self.assertEqual(self._context_url(invoice), build_invoice_pay_url(invoice))

    def test_betaalde_factuur_krijgt_geen_link(self) -> None:
        invoice = self._invoice(number="MF-2026-0801", is_paid=True)

        self.assertEqual(self._context_url(invoice), "")

    def test_creditnota_krijgt_geen_link(self) -> None:
        invoice = self._invoice(number="MF-2026-C800", is_credit_note=True)

        self.assertEqual(self._context_url(invoice), "")

    def test_knop_staat_niet_in_de_html_bij_betaalde_factuur(self) -> None:
        """Server-side weggelaten, niet alleen verborgen met JavaScript."""
        invoice = self._invoice(number="MF-2026-0802", is_paid=True)

        response = self.client.get(reverse("orders:invoice_detail", args=[invoice.pk]))

        self.assertNotContains(response, "Betaallink kopi")
