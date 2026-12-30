"""Waar de "Betaal direct"-knop in de factuurmail naartoe wijst.

PLAN_BITCOIN_FACTUUR_BETALING COMMIT_6. Bij een bakker met bitcoin gaat de knop
naar de eigen betaalpagina (waar de klant kiest); zonder bitcoin verandert er
niets aan de mail. De keuze mag geen externe call kosten: dezelfde functie
draait in de mail-worker, die geen netwerk op mag.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from core.test_base import MadeFlowTestCase
from orders.models import Invoice
from orders.services.invoice_email import _build_invoice_email_context
from orders.services.invoice_pay_page import build_invoice_pay_url
from payments.models import TenantPaymentSettings

_MOLLIE_LINK = "https://payment-link.mollie.com/payment/abc/"


class InvoiceMailPayButtonTests(MadeFlowTestCase):
    """De context-key pay_button_url stuurt alle vier de mailtemplates."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "bestellen.testbakker.nl"
        self.tenant.save(update_fields=["domain"])
        self.invoice = self._invoice()

    def _invoice(self, number: str = "MF-2026-0600", **kwargs: object) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 7, 15),
            total_excl_vat=Decimal("87.50"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("87.50"),
            payment_link_url=_MOLLIE_LINK,
            **kwargs,
        )

    def _enable_bitcoin(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()

    def test_zonder_bitcoin_blijft_de_mollie_link(self) -> None:
        ctx = _build_invoice_email_context(self.invoice, _MOLLIE_LINK)

        self.assertEqual(ctx["pay_button_url"], _MOLLIE_LINK)

    def test_met_bitcoin_wijst_de_knop_naar_de_betaalpagina(self) -> None:
        self._enable_bitcoin()

        ctx = _build_invoice_email_context(self.invoice, _MOLLIE_LINK)

        self.assertEqual(ctx["pay_button_url"], build_invoice_pay_url(self.invoice))

    def test_halve_btcpay_koppeling_telt_niet(self) -> None:
        """Fail-closed: zonder complete koppeling gewoon de Mollie-link."""
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.save()

        ctx = _build_invoice_email_context(self.invoice, _MOLLIE_LINK)

        self.assertEqual(ctx["pay_button_url"], _MOLLIE_LINK)

    def test_betaalde_factuur_krijgt_geen_betaalpagina(self) -> None:
        self._enable_bitcoin()
        betaald = self._invoice(number="MF-2026-0601", is_paid=True)

        ctx = _build_invoice_email_context(betaald, None)

        self.assertEqual(ctx["pay_button_url"], "")

    def test_geen_node_ping_bij_opbouw_van_de_context(self) -> None:
        """De mail-worker mag geen netwerk op; de gate-check blijft in de database."""
        self._enable_bitcoin()

        with patch("payments.services_btcpay.BtcpayService.health_ok") as mock_health:
            ctx = _build_invoice_email_context(self.invoice, _MOLLIE_LINK)

        mock_health.assert_not_called()
        self.assertEqual(ctx["pay_button_url"], build_invoice_pay_url(self.invoice))
