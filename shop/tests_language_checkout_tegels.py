"""Tegels afhalen en bezorgen en het verzendbedrag in de paginataal (tekstbatch 49T012).

De tegeltekst onder Bezorgen komt uit checkout-verzenden.js (browser-unit-test
checkout-tegels-talen.spec.js); hier de servertekst en de bedragnotatie van de winkel.
"""

from __future__ import annotations

import re
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.test import Client, SimpleTestCase, override_settings
from django.utils import translation

from core.test_base import TwoTenantTestCase
from shop.views.checkout import _euro_taal

TEGELS = {
    "nl": (
        '<p class="fulfilment-name">Afhalen</p>',
        "Gratis - kies je afhaallocatie",
        ">Bezorgen</p>",
    ),
    "en": (
        '<p class="fulfilment-name">Collection</p>',
        "Free - choose your collection point",
        ">Delivery</p>",
    ),
    "de": (
        '<p class="fulfilment-name">Abholung</p>',
        "Kostenlos - wähle deinen Abholort",
        ">Lieferung</p>",
    ),
    "fr": (
        '<p class="fulfilment-name">Retrait</p>',
        "Gratuit - choisissez votre point de retrait",
        ">Livraison</p>",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutTegelsLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save()
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_tegels_volgen_de_taal(self) -> None:
        for language, regels in TEGELS.items():
            with self.subTest(language=language):
                html = self.html(language)
                for regel in regels:
                    self.assertIn(regel, html)
                self.assertIn('x-html="bezorgTegelTekst"', html)


class EuroTaalTests(SimpleTestCase):
    def test_nl_ongewijzigd_en_andere_talen_eigen_notatie(self) -> None:
        verwacht = {
            "nl": "€ 1.234,50",
            "en": "€1,234.50",
            "de": "1.234,50 €",
            "fr": "1 234,50 €",
        }
        for language, tekst in verwacht.items():
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(_euro_taal(Decimal("1234.50")), tekst)
