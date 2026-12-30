"""Afrekenpagina laadt het post-zonder-dag-blok (docs/features/verzenden-per-post.md).

Vangnet naast de render-check: de module, de stijl, het vak "Versturen" en de
adres-navraag met aria-live zitten op de pagina. De state komt uit checkout-config.
"""

from __future__ import annotations

from django.test import override_settings

from core.test_base import TwoTenantTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutVerzendenTemplateTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.response = self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)

    def test_module_en_stijl_geladen(self) -> None:
        self.assertContains(self.response, "js/webshop/checkout-verzenden.js")
        self.assertContains(self.response, "webshop/css/pages/_checkout-verzenden.css")

    def test_vak_versturen_en_navraag(self) -> None:
        self.assertContains(self.response, '<p class="section-label">Versturen</p>', html=False)
        self.assertContains(self.response, 'class="checkout-adres-navraag" aria-live="polite"')
        self.assertContains(self.response, 'id="checkout-shipping-address"')
        # Navraagtekst komt van de server en gaat via x-text, nooit x-html.
        self.assertContains(self.response, 'x-text="adresNavraag"')

    def test_kalender_alleen_bij_dag_kiezen(self) -> None:
        self.assertContains(self.response, 'x-show="!dateLocked && dagKiezen"')

    def test_verzendsoort_blok_uit_quote(self) -> None:
        self.assertContains(self.response, 'class="checkout-verzend-soort" aria-live="polite"')
        self.assertContains(self.response, 'x-text="verzendSoortZin"')
        self.assertContains(self.response, "Verzendkosten worden bij het afrekenen berekend.")
