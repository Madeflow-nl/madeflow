"""Adres- en factuurvelden van de checkout in vier talen (tekstbatch 49T007)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

REGELS = {
    "nl": (
        '<p class="section-label">Factuuradres</p>',
        '<label class="field-label">Adres *</label>',
        '<label class="field-label">Postcode *</label>',
        '<label class="field-label">Plaats *</label>',
        'BTW-id<span class="field-optional">(optioneel)</span>',
        'KvK-nummer<span class="field-optional">(optioneel)</span>',
        '<p class="section-label">Je recepten komen per mail naar dit adres.</p>',
        'for="checkout-shipping-address">Adres *</label>',
        '@click="bevestigAdres()">Ja, klopt</button>',
        '@click="pasAdresAan()">Aanpassen</button>',
        'for="checkout-huisnummer">Huisnr. *</label>',
        'for="checkout-toevoeging">Toev.</label>',
        'for="checkout-straat">Straat *</label>',
        'for="checkout-plaats">Plaats *</label>',
        'placeholder="NL123456789B01"',
    ),
    "en": (
        '<p class="section-label">Billing address</p>',
        '<label class="field-label">Address *</label>',
        '<label class="field-label">Town or city *</label>',
        'VAT number<span class="field-optional">(optional)</span>',
        'Chamber of Commerce (KvK) number<span class="field-optional">(optional)</span>',
        '<p class="section-label">Your recipes will be sent by email to this address.</p>',
        '@click="bevestigAdres()">Yes, that is right</button>',
        'for="checkout-huisnummer">House no. *</label>',
        'for="checkout-straat">Street *</label>',
        'placeholder="NL123456789B01"',
    ),
    "de": (
        '<label class="field-label">Postleitzahl *</label>',
        'for="checkout-straat">Straße *</label>',
        '@click="pasAdresAan()">Ändern</button>',
    ),
    "fr": (
        '<p class="section-label">Adresse de facturation</p>',
        'for="checkout-toevoeging">Compl.</label>',
        '@click="bevestigAdres()">Oui, c’est exact</button>',
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutAdressenLanguageTests(TwoTenantTestCase):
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

    def test_vaste_teksten_volgen_de_taal(self) -> None:
        for language, regels in REGELS.items():
            with self.subTest(language=language):
                html = self.html(language)
                for regel in regels:
                    self.assertIn(regel, html)

    def test_geen_nl_veldlabel_meer_in_een_andere_taal(self) -> None:
        html = self.html("fr")
        for nl in (">Naam *<", ">Plaats *<", ">Postcode *<", ">Factuuradres<", "(optioneel)"):
            self.assertNotIn(nl, html)
