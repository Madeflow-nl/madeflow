"""Contactgegevens in het checkoutformulier in vier talen (tekstbatch 49T006)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

REGELS = {
    "nl": (
        '<span class="checkout-step-num" aria-hidden="true">2</span>Jouw gegevens</h2>',
        '<label class="field-label">Naam *</label>',
        '<label class="field-label">Telefoonnummer *</label>',
        '<label class="field-label">E-mailadres *</label>',
        'Bedrijfsnaam<span class="field-optional">(optioneel)</span>',
        'Opmerkingen<span class="field-optional">(optioneel)</span>',
        '<p class="checkbox-label">Ik wil graag een factuur ontvangen</p>',
        '<p class="checkbox-sublabel">Op een apart factuuradres</p>',
        '<p class="section-label">Bezorggegevens</p>',
        '<p class="checkbox-label">Ander factuuradres</p>',
        '<p class="checkbox-sublabel">Factuur op een ander adres ontvangen</p>',
    ),
    "en": (
        '<span class="checkout-step-num" aria-hidden="true">2</span>Your details</h2>',
        '<label class="field-label">Name *</label>',
        '<label class="field-label">Phone number *</label>',
        '<label class="field-label">Email address *</label>',
        'Company name<span class="field-optional">(optional)</span>',
        'Comments<span class="field-optional">(optional)</span>',
        '<p class="checkbox-label">I would like to receive an invoice</p>',
        '<p class="checkbox-sublabel">To a separate billing address</p>',
        '<p class="section-label">Delivery details</p>',
        '<p class="checkbox-label">Different billing address</p>',
        '<p class="checkbox-sublabel">Receive the invoice at a different address</p>',
    ),
    "de": (
        '<label class="field-label">E-Mail-Adresse *</label>',
        'Firmenname<span class="field-optional">(optional)</span>',
    ),
    "fr": (
        '<label class="field-label">Nom *</label>',
        'Remarques<span class="field-optional">(facultatif)</span>',
        '<p class="checkbox-label">Je souhaite recevoir une facture</p>',
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutGegevensLanguageTests(TwoTenantTestCase):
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

    def test_label_en_optioneel_blijven_aparte_elementen(self) -> None:
        html = self.html("de")
        self.assertGreaterEqual(html.count('<span class="field-optional">(optional)</span>'), 4)
