"""Tests voor de publieke factuur-betaalpagina (PLAN_BITCOIN_FACTUUR_BETALING COMMIT_5).

De token-lookup gaat altijd samen met de tenant van de host: een token van
bakker A op de host van bakker B bestaat niet. Verder fail-closed: creditnota's
en al betaalde facturen krijgen geen betaalknop, en een methode die niet
openstaat wordt geweigerd ook als iemand het POST-veld verzint.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import override_settings

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import Invoice
from orders.services.invoice_pay_page import build_invoice_pay_url
from payments.models import Payment, TenantPaymentSettings
from payments.services_btcpay import BtcpayError

_GATE = "shop.views.invoice_pay.bitcoin_gate_open"
_CREATE = "payments.services_btcpay.BtcpayService.create_invoice_for_invoice"


@override_settings(ALLOWED_HOSTS=["*"])
class _InvoicePayTestBase(TwoTenantTestCase):
    """Onbetaalde factuur met Mollie-betaallink op de eigen shop-host."""

    def setUp(self) -> None:
        super().setUp()
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()
        self.invoice = self._invoice()

    def _invoice(
        self,
        *,
        number: str = "MF-2026-0142",
        tenant: Tenant | None = None,
        is_paid: bool = False,
        is_credit_note: bool = False,
        payment_link: str = "https://payment-link.mollie.com/payment/abc/",
    ) -> Invoice:
        return Invoice.objects.create(
            tenant=tenant or self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 8, 9),
            total_excl_vat=Decimal("87.50"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("87.50"),
            is_paid=is_paid,
            is_credit_note=is_credit_note,
            payment_link_url=payment_link,
        )

    def _url(self, invoice: Invoice | None = None) -> str:
        return f"/betaal/f/{(invoice or self.invoice).pay_token}/"


class InvoicePayLookupTests(_InvoicePayTestBase):
    """Wie de pagina mag zien, en wie een 404 krijgt."""

    @patch(_GATE, return_value=False)
    def test_geldig_token_toont_bedrag_en_vervaldatum(self, _gate: MagicMock) -> None:
        resp = self.client.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "webshop/invoice_pay.html")
        self.assertContains(resp, "MF-2026-0142")
        self.assertContains(resp, "87,50")

    @patch(_GATE, return_value=False)
    def test_token_van_andere_tenant_geeft_404(self, _gate: MagicMock) -> None:
        """Cross-tenant: het token bestaat wel, maar niet op deze host."""
        vreemde = self._invoice(number="AB-2026-0001", tenant=self.other_tenant)

        resp = self.client.get(self._url(vreemde), HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 404)

    @patch(_GATE, return_value=False)
    def test_onbekend_token_geeft_404(self, _gate: MagicMock) -> None:
        resp = self.client.get("/betaal/f/" + "0" * 32 + "/", HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 404)

    @patch(_GATE, return_value=False)
    def test_creditnota_geeft_404(self, _gate: MagicMock) -> None:
        """Op een creditnota valt niets te betalen."""
        credit = self._invoice(number="MF-2026-C001", is_credit_note=True)

        resp = self.client.get(self._url(credit), HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 404)


class InvoicePayMethodVisibilityTests(_InvoicePayTestBase):
    """Welke knoppen er staan, hangt af van wat echt open staat."""

    @patch(_GATE, return_value=True)
    def test_beide_methodes_bij_open_gate(self, _gate: MagicMock) -> None:
        resp = self.client.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN)

        self.assertContains(resp, "Betaal met iDEAL of kaart")
        self.assertContains(resp, "Betaal met Bitcoin")

    @patch(_GATE, return_value=False)
    def test_alleen_mollie_bij_dichte_gate(self, _gate: MagicMock) -> None:
        """Node uit of bitcoin uit: geen kale foutpagina, gewoon de Mollie-route."""
        resp = self.client.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN)

        self.assertContains(resp, "Betaal met iDEAL of kaart")
        self.assertNotContains(resp, "Betaal met Bitcoin")

    @patch(_GATE, return_value=True)
    def test_zonder_mollie_link_alleen_bitcoin(self, _gate: MagicMock) -> None:
        zonder = self._invoice(number="MF-2026-0143", payment_link="")

        resp = self.client.get(self._url(zonder), HTTP_HOST=self.TENANT_DOMAIN)

        self.assertNotContains(resp, "Betaal met iDEAL of kaart")
        self.assertContains(resp, "Betaal met Bitcoin")

    @patch(_GATE, return_value=True)
    def test_betaalde_factuur_toont_status_zonder_knoppen(self, _gate: MagicMock) -> None:
        betaald = self._invoice(number="MF-2026-0144", is_paid=True)

        resp = self.client.get(self._url(betaald), HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Deze factuur is betaald")
        self.assertNotContains(resp, "Betaal met Bitcoin")


class InvoicePayMethodeFocusTests(_InvoicePayTestBase):
    """De QR per methode op de factuur-PDF opent de pagina met alleen die knop."""

    @patch(_GATE, return_value=True)
    def test_methode_bitcoin_toont_alleen_bitcoin(self, _gate: MagicMock) -> None:
        resp = self.client.get(self._url() + "?methode=bitcoin", HTTP_HOST=self.TENANT_DOMAIN)

        self.assertContains(resp, "Betaal met Bitcoin")
        self.assertNotContains(resp, "Betaal met iDEAL of kaart")
        self.assertContains(resp, "Andere betaalwijze kiezen")

    @patch(_GATE, return_value=True)
    def test_methode_ideal_toont_alleen_ideal(self, _gate: MagicMock) -> None:
        resp = self.client.get(self._url() + "?methode=ideal", HTTP_HOST=self.TENANT_DOMAIN)

        self.assertContains(resp, "Betaal met iDEAL of kaart")
        self.assertNotContains(resp, "Betaal met Bitcoin")

    @patch(_GATE, return_value=False)
    def test_niet_beschikbare_methode_toont_wat_er_wel_is(self, _gate: MagicMock) -> None:
        """Bitcoin-QR gescand terwijl de node uit staat: geen lege pagina."""
        resp = self.client.get(self._url() + "?methode=bitcoin", HTTP_HOST=self.TENANT_DOMAIN)

        self.assertContains(resp, "Betaal met iDEAL of kaart")
        self.assertNotContains(resp, "Andere betaalwijze kiezen")

    @patch(_GATE, return_value=True)
    def test_onbekende_methode_toont_alles(self, _gate: MagicMock) -> None:
        resp = self.client.get(self._url() + "?methode=paypal", HTTP_HOST=self.TENANT_DOMAIN)

        self.assertContains(resp, "Betaal met iDEAL of kaart")
        self.assertContains(resp, "Betaal met Bitcoin")


class InvoicePayPostTests(_InvoicePayTestBase):
    """POST: start de gekozen betaling, of weiger fail-closed."""

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_bitcoin_maakt_invoice_en_stuurt_naar_checkout(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        payment = Payment(invoice=self.invoice, amount=Decimal("87.50"))
        mock_create.return_value = (payment, "https://btcpay.example.nl/i/abc123")

        resp = self.client.post(self._url(), {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN)

        # Geen 302: de CSP (form-action 'self') zou die stil weigeren. In plaats
        # daarvan een doorstuurpagina op de eigen host met een gewone link.
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "webshop/payment_redirect.html")
        self.assertContains(resp, 'href="https://btcpay.example.nl/i/abc123"')
        # De BTCPay-redirect komt terug op deze pagina, server-side gebouwd.
        _, kwargs = mock_create.call_args
        self.assertEqual(kwargs["redirect_url"], build_invoice_pay_url(self.invoice))

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_mollie_stuurt_door_zonder_btcpay_call(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        """De Mollie-link staat al in de database; alleen doorsturen dus."""
        resp = self.client.post(self._url(), {"method": "mollie"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "webshop/payment_redirect.html")
        self.assertContains(resp, 'href="https://payment-link.mollie.com/payment/abc/"')
        mock_create.assert_not_called()

    @patch(_GATE, return_value=True)
    def test_mollie_zegt_niets_over_een_koers(self, _gate: MagicMock) -> None:
        """De 15-minuten-regel geldt voor bitcoin, niet voor iDEAL."""
        resp = self.client.post(self._url(), {"method": "mollie"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertNotContains(resp, "koers")

    @patch(_GATE, return_value=False)
    @patch(_CREATE)
    def test_bitcoin_met_dichte_gate_weigert(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        """Verzonnen POST-veld komt niet langs de voordeur."""
        resp = self.client.post(self._url(), {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        mock_create.assert_not_called()
        self.assertContains(resp, "niet beschikbaar")

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_betaalde_factuur_maakt_geen_nieuwe_invoice(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        betaald = self._invoice(number="MF-2026-0145", is_paid=True)

        resp = self.client.post(
            self._url(betaald), {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN
        )

        self.assertEqual(resp.status_code, 200)
        mock_create.assert_not_called()

    @patch(_GATE, return_value=True)
    @patch(_CREATE, side_effect=BtcpayError("node down"))
    def test_node_onbereikbaar_toont_nette_melding(
        self, _create: MagicMock, _gate: MagicMock
    ) -> None:
        resp = self.client.post(self._url(), {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "lukt nu even niet")


class InvoicePayRatelimitTests(_InvoicePayTestBase):
    """Token-brute-force en invoice-spam afknijpen op de POST."""

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_elfde_post_wordt_geblokkeerd(self, mock_create: MagicMock, _gate: MagicMock) -> None:
        mock_create.return_value = (None, "https://btcpay.example.nl/i/x")
        with override_settings(RATELIMIT_ENABLE=True):
            for i in range(10):
                ok = self.client.post(
                    self._url(), {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN
                )
                # Niet alleen op 200 controleren: de foutpagina geeft die ook.
                # De doorstuurpagina is het echte succes-signaal.
                self.assertTemplateUsed(
                    ok, "webshop/payment_redirect.html", msg_prefix=f"POST {i + 1}"
                )
            blocked = self.client.post(
                self._url(), {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN
            )

        # Geen kale 403 meer: de bitcoin-rem grijpt nu binnen de view, zodat de
        # klant op zijn eigen betaalpagina blijft met een leesbare melding. De
        # pagina-rem daarboven (30/m) blijft de harde stop voor botverkeer.
        self.assertEqual(blocked.status_code, 200)
        self.assertTemplateNotUsed(blocked, "webshop/payment_redirect.html")
        self.assertContains(blocked, "Wacht even en probeer opnieuw")


class InvoicePayUrlHelperTests(_InvoicePayTestBase):
    """De URL-helper bouwt op de eigen shop-host, zonder request-context."""

    def test_url_gebruikt_shop_domein_en_token(self) -> None:
        url = build_invoice_pay_url(self.invoice)

        self.assertTrue(url.endswith(f"/betaal/f/{self.invoice.pay_token}/"))
        self.assertIn(self.tenant.get_shop_domain(), url)


class InvoicePayNoExternalRedirectTests(_InvoicePayTestBase):
    """Guardrail: deze view mag op een POST nooit naar een externe host redirecten.

    De webshop-CSP heeft ``form-action 'self'``, en browsers passen die directive
    toe op de hele redirect-keten na een formulier-submit. Een 302 naar Mollie of
    de BTCPay-node wordt dan STIL geweigerd: de klant ziet een pagina die niets
    doet. Dat is precies wat er op productie gebeurde (26 jul 2026).

    Django's testclient volgt redirects zonder CSP, dus een gewone
    ``assertEqual(resp.url, ...)`` blijft groen terwijl de echte browser weigert.
    Deze test pint daarom de regel zelf, en dekt ook een derde betaalmethode die
    later wordt toegevoegd.
    """

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_geen_enkele_post_redirect_naar_een_andere_host(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        mock_create.return_value = (None, "https://btcpay.example.nl/i/abc123")

        for methode in ("bitcoin", "mollie", "verzonnen"):
            with self.subTest(methode=methode):
                resp = self.client.post(
                    self._url(), {"method": methode}, HTTP_HOST=self.TENANT_DOMAIN
                )

                if resp.status_code in (301, 302, 303, 307, 308):
                    doel = resp.headers.get("Location", "")
                    self.assertFalse(
                        doel.startswith(("http://", "https://")),
                        f"Redirect naar externe host op method={methode}: {doel}. "
                        "De CSP (form-action 'self') weigert dat stil; gebruik een "
                        "doorstuurpagina op de eigen host.",
                    )

    @patch(_GATE, return_value=True)
    def test_mollie_knop_post_naar_de_eigen_host(self, _gate: MagicMock) -> None:
        """De knop mag posten, zolang de view daarna niet naar buiten redirect.

        Stond eerder als `<a href>` in de pagina, juist om deze CSP-val te
        ontlopen. Dat kostte de hercheck bij de klik: de pagina besliste bij het
        laden of de factuur nog openstond. Nu post hij naar `self` en doet de
        doorstuurpagina het externe stuk.
        """
        html = self.client.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN).content.decode()

        self.assertIn('name="method" value="mollie"', html)
        self.assertNotIn('href="https://payment-link.mollie.com/payment/abc/"', html)


class InvoicePayUitlegLinkTests(_InvoicePayTestBase):
    """De uitleg-link staat er alleen als bitcoin ook echt aangeboden wordt."""

    @patch(_GATE, return_value=True)
    def test_link_bij_open_gate(self, _gate: MagicMock) -> None:
        resp = self.client.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN)

        self.assertContains(resp, "Wat is Bitcoin?")
        self.assertContains(resp, "https://l3and3r.org/")

    @patch(_GATE, return_value=True)
    def test_link_opent_in_nieuw_tabblad(self, _gate: MagicMock) -> None:
        """Een half afgeronde betaling mag niet verdwijnen door op uitleg te klikken."""
        html = self.client.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN).content.decode()

        blok = html[html.index("l3and3r.org") - 200 : html.index("l3and3r.org") + 200]
        self.assertIn('target="_blank"', blok)
        self.assertIn('rel="noopener noreferrer"', blok)

    @patch(_GATE, return_value=False)
    def test_geen_link_zonder_bitcoin(self, _gate: MagicMock) -> None:
        resp = self.client.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN)

        self.assertNotContains(resp, "Wat is Bitcoin?")


class InvoicePayHercheckBijKlikTests(_InvoicePayTestBase):
    """Een oud tabblad mag geen tweede betaling starten.

    Scenario: de klant opent de betaalpagina, betaalt met bitcoin, en klikt in
    hetzelfde (nu verouderde) tabblad daarna alsnog op iDEAL. De knop was een
    `<a href>` met de Mollie-link erin gebakken, dus die klik ging gewoon door
    en de bakker moest met de hand terugstorten. Nu post elke knop naar de eigen
    view, die de factuur vers uit de database haalt.
    """

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_inmiddels_betaald_stuurt_niet_meer_door(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        # De pagina is geladen toen de factuur nog openstond.
        html = self.client.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN).content.decode()
        self.assertIn('name="method" value="mollie"', html)

        # Ondertussen komt de bitcoin-betaling binnen.
        self.invoice.is_paid = True
        self.invoice.save(update_fields=["is_paid"])

        resp = self.client.post(self._url(), {"method": "mollie"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertTemplateNotUsed(resp, "webshop/payment_redirect.html")
        self.assertNotContains(resp, "https://payment-link.mollie.com/payment/abc/")
        mock_create.assert_not_called()

    @patch(_GATE, return_value=True)
    def test_inmiddels_betaald_legt_uit_waarom(self, _gate: MagicMock) -> None:
        """Geen kale foutmelding, maar de reden: er valt niets meer te betalen."""
        self.invoice.is_paid = True
        self.invoice.save(update_fields=["is_paid"])

        resp = self.client.post(self._url(), {"method": "mollie"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertContains(resp, "Deze factuur is betaald")
        self.assertNotContains(resp, "Ververs de pagina")

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_bitcoin_op_een_inmiddels_betaalde_factuur_ook_niet(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        """Dezelfde grendel, andersom: eerst iDEAL betaald, dan bitcoin geklikt."""
        self.invoice.is_paid = True
        self.invoice.save(update_fields=["is_paid"])

        resp = self.client.post(self._url(), {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertContains(resp, "Deze factuur is betaald")
        mock_create.assert_not_called()

    @patch(_GATE, return_value=True)
    def test_mollie_link_staat_niet_meer_in_de_pagina_zelf(self, _gate: MagicMock) -> None:
        """Guardrail: staat de bestemming in de HTML, dan veroudert hij stil.

        Zolang de URL in de pagina is gebakken, kan een tabblad van gisteren hem
        blijven gebruiken, hoe vaak de server ook van mening verandert.
        """
        html = self.client.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN).content.decode()

        self.assertNotIn("payment-link.mollie.com", html)


class InvoicePayNietUitDeCacheTests(_InvoicePayTestBase):
    """De betaalpagina mag nooit uit de browsercache komen.

    Twee redenen tegelijk: de pagina toont of er nog te betalen valt (een
    herleefde kopie laat een betaalde factuur onbetaald lijken), en hij draagt
    sinds de POST-knoppen een CSRF-token, dat in een oude kopie verlopen kan
    zijn. Zelfde maatregel als de order-statuspagina.
    """

    @patch(_GATE, return_value=True)
    def test_pagina_zet_no_store(self, _gate: MagicMock) -> None:
        resp = self.client.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN)

        self.assertIn("no-store", resp.headers.get("Cache-Control", ""))


@override_settings(RATELIMIT_ENABLE=True)
class InvoicePayRatelimitScopeTests(_InvoicePayTestBase):
    """De rem van de dure tak mag de gratis tak niet opeten.

    De 10-per-minuut zat er om BTCPay-invoice-spam te remmen. Sinds ook de
    Mollie-knop post, zouden kliks die geen enkele externe call kosten dat
    budget opsouperen; achter een kantoor-NAT delen bovendien alle klanten een
    IP. De pagina heeft nu een ruimere rem en bitcoin een eigen strakke.
    """

    def setUp(self) -> None:
        super().setUp()
        # Alle pogingen horen in hetzelfde venster, ook rond een echte tijdgrens.
        limiter_clock = self.enterContext(patch("django_ratelimit.core.time"))
        limiter_clock.time.return_value = 1_800_000_000
        # De rem telt in de cache, en die overleeft tussen tests binnen een run.
        cache.clear()

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_mollie_blijft_werken_voorbij_de_bitcoin_rem(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        for _ in range(12):
            resp = self.client.post(self._url(), {"method": "mollie"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "webshop/payment_redirect.html")
        mock_create.assert_not_called()

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_bitcoin_stopt_met_een_leesbare_melding(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        """Geen kale 403 van de webserver: de klant blijft op zijn eigen pagina."""
        mock_create.return_value = (None, "https://btcpay.example.nl/i/abc123")

        for _ in range(11):
            resp = self.client.post(
                self._url(), {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN
            )

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Wacht even en probeer opnieuw")
        self.assertEqual(mock_create.call_count, 10)


class InvoicePayKlemBijVerlopenTokenTests(_InvoicePayTestBase):
    """Een verlopen CSRF-token mag de klant niet kwijtraken.

    Prijs van de POST-knoppen: een token verloopt (Django ververst het geheim
    zodra iemand in- of uitlogt op de webshop), en juist het tabblad dat al een
    dag openstaat heeft het grootste risico. Als `<a href>` kon dat niet
    gebeuren. De foutpagina moet dus terugleiden naar de factuur, niet naar de
    homepage: de klant heeft die pagina alleen via een mail of PDF gevonden.
    """

    @patch(_GATE, return_value=True)
    def test_foutpagina_wijst_terug_naar_de_factuur(self, _gate: MagicMock) -> None:
        from django.test import Client

        streng = Client(enforce_csrf_checks=True)

        resp = streng.post(self._url(), {"method": "mollie"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 403)
        self.assertTemplateUsed(resp, "webshop/403_csrf.html")
        self.assertContains(resp, f'href="{self._url()}"', status_code=403)


class WebshopHeeftEenNette403Tests(_InvoicePayTestBase):
    """De webshop had wel een 404- en 500-pagina, maar geen 403.

    Een geblokkeerde klant kreeg daardoor het kale "403 Forbidden" van Django,
    want die zoekt `templates/403.html` en dat bestand bestaat niet. Uitgerekend
    midden in een betaling.
    """

    def test_shop_urlconf_heeft_een_403_handler(self) -> None:
        import shop.urls

        self.assertTrue(hasattr(shop.urls, "handler403"))

    @patch(_GATE, return_value=True)
    @patch(_CREATE)
    def test_geblokkeerde_klant_ziet_een_gewone_pagina(
        self, mock_create: MagicMock, _gate: MagicMock
    ) -> None:
        """Voorbij de pagina-rem: nette uitleg in plaats van serverjargon."""
        from django.core.cache import cache

        cache.clear()
        mock_create.return_value = (None, "https://btcpay.example.nl/i/x")

        with override_settings(RATELIMIT_ENABLE=True):
            for _ in range(31):
                resp = self.client.post(
                    self._url(), {"method": "mollie"}, HTTP_HOST=self.TENANT_DOMAIN
                )

        self.assertEqual(resp.status_code, 403)
        self.assertTemplateUsed(resp, "webshop/403.html")
        self.assertNotContains(resp, "Forbidden", status_code=403)
