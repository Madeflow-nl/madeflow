"""Doorstuurteksten van factuur betalen en vaste bestelling in vier talen (tekstbatch 81T011).

De factuurpagina volgt de documenttaal van de factuur (`Invoice.language`); de doorstuurpagina
van de vaste bestelling volgt de paginataal.
"""

from __future__ import annotations

import re
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import AnonymousUser
from django.test import Client, RequestFactory, override_settings
from django.utils import translation

from orders.models import Invoice
from payments.models import Payment
from payments.services_btcpay import BtcpayError
from shop.tests_invoice_pay import _CREATE, _GATE, _InvoicePayTestBase
from shop.views.recurring_confirm import _redirect_page


def _plat(response_content: bytes) -> str:
    html = " ".join(response_content.decode().split())
    return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))


class FactuurDoorsturenLanguageTests(_InvoicePayTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def post(self, language: str, method: str) -> str:
        Invoice.objects.filter(pk=self.invoice.pk).update(language=language)
        response = Client().post(self._url(), {"method": method}, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return _plat(response.content)

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_doorstuurpagina_bitcoin_volgt_de_factuurtaal(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        mock_create.return_value = (
            Payment(invoice=self.invoice, amount=Decimal("87.50")),
            "https://btcpay.example.nl/i/abc123",
        )
        html = self.post("en", "bitcoin")
        self.assertIn('<meta property="og:title" content="Redirecting | ', html)
        self.assertIn('<h1 class="status-title">Your Bitcoin payment is ready</h1>', html)
        self.assertIn("We are taking you to the payment page for invoice MF-2026-0142.", html)
        self.assertIn("The exchange rate is fixed for about 15 minutes.", html)
        html = self.post("de", "bitcoin")
        self.assertIn("Wir leiten dich zur Zahlungsseite für Rechnung MF-2026-0142 weiter.", html)
        html = self.post("nl", "bitcoin")
        self.assertIn('<meta property="og:title" content="Doorsturen | ', html)
        self.assertIn("We sturen je door naar de betaalpagina voor factuur MF-2026-0142.", html)
        self.assertIn("De koers staat ongeveer 15 minuten vast. Lukt het niet op tijd,", html)

    @patch(_GATE, return_value=True)
    def test_mollie_doorsturen_zonder_koersregel(self, _gate: MagicMock) -> None:
        html = self.post("fr", "mollie")
        self.assertIn('<h1 class="status-title">Votre paiement est prêt</h1>', html)
        self.assertIn("Nous vous redirigeons vers la page de paiement de la facture", html)
        self.assertNotIn("Le cours est fixé", html)

    @patch(_GATE, return_value=True)
    @patch(_CREATE, side_effect=BtcpayError("node down"))
    def test_meldingen_volgen_de_factuurtaal(self, _create: MagicMock, _gate: MagicMock) -> None:
        html = self.post("fr", "bitcoin")
        self.assertIn('<meta property="og:title" content="Paiement | ', html)
        self.assertIn("Le paiement en bitcoin ne fonctionne pas pour le moment.", html)
        self.assertIn(">Qu’est-ce que le bitcoin ?</a>", html)
        html = self.post("en", "contant")
        self.assertIn("This payment method is not available right now.", html)

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_te_vaak_geprobeerd_volgt_de_factuurtaal(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        mock_create.return_value = (None, "https://btcpay.example.nl/i/x")
        with override_settings(RATELIMIT_ENABLE=True):
            for _ in range(10):
                self.post("de", "bitcoin")
            html = self.post("de", "bitcoin")
        self.assertIn("Du hast das gerade schon ein paar Mal versucht.", html)


@override_settings(ROOT_URLCONF="shop.urls")
class VasteBestellingDoorsturenLanguageTests(_InvoicePayTestBase):
    def render(self, language: str) -> str:
        request = RequestFactory().get("/", HTTP_HOST=self.TENANT_DOMAIN)
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = AnonymousUser()
        request.urlconf = "shop.urls"  # type: ignore[attr-defined]
        with translation.override(language):
            return _plat(_redirect_page(request, "https://www.mollie.com/checkout/x").content)

    def test_doorstuurpagina_volgt_de_paginataal(self) -> None:
        html = self.render("de")
        self.assertIn('<h1 class="status-title">Deine Zahlung ist bereit</h1>', html)
        self.assertIn("Diese erste Zahlung ist zugleich dein Lastschriftmandat.", html)
        self.assertIn('<meta property="og:title" content="Weiterleitung | ', html)
        html = self.render("nl")
        self.assertIn(
            "We sturen je door naar iDEAL. Deze eerste betaling is meteen je machtiging.", html
        )
