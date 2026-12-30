"""Factuur-betaalpagina in vier talen (tekstbatch 81T010).

De pagina volgt de documenttaal van de factuur (`Invoice.language`, COMMIT_81), niet de
taalcookie: de bezoeker krijgt dezelfde taal als op de factuur zelf.
"""

from __future__ import annotations

import re
from unittest.mock import MagicMock, patch

from django.test import Client

from orders.models import Invoice
from shop.tests_invoice_pay import _GATE, _InvoicePayTestBase

REGELS = {
    "nl": (
        "<title>Factuur MF-2026-0142 betalen - ",
        '<h1 class="status-title">Factuur MF-2026-0142</h1>',
        '<span class="cd-label">Bedrag</span><span class="cd-value">€ 87,50</span>',
        '<span class="cd-label">Vervaldatum</span><span class="cd-value">9 augustus 2026</span>',
        "Betaal met iDEAL of kaart</button>",
        "Betaal met Bitcoin</button>",
        "Na een geslaagde betaling zetten we de factuur automatisch op betaald.",
    ),
    "en": (
        "<title>Pay invoice MF-2026-0142 - ",
        '<h1 class="status-title">Invoice MF-2026-0142</h1>',
        '<p class="status-subtitle">Pay online, instantly and securely.</p>',
        '<span class="cd-label">Amount</span><span class="cd-value">€87.50</span>',
        '<span class="cd-label">Due date</span><span class="cd-value">9 August 2026</span>',
        "Pay with iDEAL or card</button>",
        "Pay with Bitcoin</button>",
    ),
    "de": (
        '<span class="cd-label">Betrag</span><span class="cd-value">87,50 €</span>',
        "Mit iDEAL oder Karte bezahlen</button>",
    ),
    "fr": ('<h1 class="status-title">Facture MF-2026-0142</h1>', "Payer en bitcoin</button>"),
}


class FactuurBetalenLanguageTests(_InvoicePayTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def in_taal(self, invoice: Invoice, language: str) -> Invoice:
        # Testopbouw: de documenttaal staat vast vanaf aanmaken; hier direct gezet.
        Invoice.objects.filter(pk=invoice.pk).update(language=language)
        invoice.refresh_from_db()
        return invoice

    def html(self, language: str, invoice: Invoice | None = None) -> str:
        invoice = self.in_taal(invoice or self.invoice, language)
        response = Client().get(self._url(invoice), HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    @patch(_GATE, return_value=True)
    def test_open_factuur_volgt_de_paginataal(self, _gate: MagicMock) -> None:
        for language, regels in REGELS.items():
            with self.subTest(language=language):
                html = self.html(language)
                for regel in regels:
                    self.assertIn(regel, html)

    @patch(_GATE, return_value=False)
    def test_betaald_en_zonder_online_betalen_volgen_de_paginataal(self, _gate: MagicMock) -> None:
        betaald = self._invoice(number="MF-2026-0143", is_paid=True)
        html = self.html("en", betaald)
        self.assertIn('<h1 class="status-title">This invoice has been paid</h1>', html)
        self.assertIn("We have recorded invoice MF-2026-0143 as paid.", html)
        zonder = self._invoice(number="MF-2026-0144", payment_link="")
        html = self.html("de", zonder)
        self.assertIn("Online-Zahlung ist für diese Rechnung nicht verfügbar.", html)
        zonder_nl = self._invoice(number="MF-2026-0145", payment_link="")
        html = self.html("nl", zonder_nl)
        self.assertIn(
            "Online betalen is voor deze factuur niet beschikbaar. Maak het bedrag over volgens",
            html,
        )
