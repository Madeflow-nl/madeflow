"""Logo-rij in de webshop-footer en bitcoin in het betaalblok (docs/mockups/bitcoin_betaalblok_footer/)."""

from __future__ import annotations

from django.template import Context, Template
from django.test import RequestFactory, override_settings

from core.test_base import MadeFlowTestCase
from payments.models import TenantPaymentSettings

FOOTER = '{% include "webshop/includes/_footer.html" %}'


@override_settings(ROOT_URLCONF="shop.urls")
class FooterMerkenTests(MadeFlowTestCase):
    def _zet_bitcoin_aan(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        instellingen, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        instellingen.btcpay_server_url = "https://btcpay.example.nl"
        instellingen.btcpay_store_id = "store123"
        instellingen.btcpay_api_key = "token_abc"
        instellingen.btcpay_webhook_secret = "whsec_xyz"
        instellingen.save()

    def _footer(self) -> str:
        verzoek = RequestFactory().get("/")
        verzoek.tenant = self.tenant  # type: ignore[attr-defined]
        return Template(FOOTER).render(
            Context({"request": verzoek, "tenant": self.tenant, "tenant_name": "X"})
        )

    def test_zonder_bitcoin_alleen_madeflow(self) -> None:
        html = self._footer()
        self.assertIn("Powered by", html)
        self.assertIn('href="https://madeflow.nl"', html)
        self.assertNotIn("Betalen met", html)

    def test_met_bitcoin_staat_bitcoin_vooraan(self) -> None:
        self._zet_bitcoin_aan()
        html = self._footer()
        self.assertIn("Betalen met", html)
        self.assertLess(html.index("Betalen met"), html.index("Powered by"))

    def test_halve_koppeling_toont_geen_bitcoin(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        self.assertNotIn("Betalen met", self._footer())

    def test_betaalblok_bitcoin_logo_voor_ideal(self) -> None:
        html = Template('{% include "webshop/checkout/_pay_section.html" %}').render(Context({}))
        self.assertIn('x-show="bitcoinAangeboden"', html)
        self.assertLess(html.index("img/payment/bitcoin.svg"), html.index("ideal.svg"))
