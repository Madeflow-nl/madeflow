"""Cadeaucodemeldingen en betaalkeuze van de checkout in vier talen (tekstbatch 49T017).

De meldingen in de browser (leeg veld, geen verbinding) borgt
`tests-browser/unit/checkout-cadeau-talen.spec.js`.
"""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import translation

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.serializers.quote import GiftQuoteSerializer
from gifts.services.quote import (
    GIFT_INVALID,
    GIFT_USED,
    GiftCredential,
    GiftQuoteError,
    gift_input_errors,
)
from gifts.tests_services_quote import make_gift_setup

ONGELDIG = {
    "nl": "Deze cadeaucode is ongeldig of verlopen.",
    "en": "This gift code is invalid or has expired.",
    "de": "Dieser Gutscheincode ist ungültig oder abgelaufen.",
    "fr": "Ce code cadeau est invalide ou a expiré.",
}
BETAALKEUZE = {
    "nl": ('<h3 id="payment-sheet-title">Hoe wil je betalen?</h3>', 'aria-label="Sluiten"'),
    "en": ('<h3 id="payment-sheet-title">How would you like to pay?</h3>', "Your order</p>"),
    "de": ('<h3 id="payment-sheet-title">Wie möchtest du bezahlen?</h3>', "<span>Summe</span>"),
    "fr": ('<h3 id="payment-sheet-title">Comment souhaitez-vous payer ?</h3>',),
}


@override_settings(ALLOWED_HOSTS=["*"])
class CadeaufoutenLanguageTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        self.grant = make_gift_setup(self.tenant, self.vat_laag, self.price_category)

    def client_in(self, language: str) -> Client:
        client = Client(HTTP_HOST=self.tenant.get_shop_domain())
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        return client

    def test_quote_api_meldt_in_de_paginataal_met_vaste_reden(self) -> None:
        for language, tekst in ONGELDIG.items():
            with self.subTest(language=language):
                response = self.client_in(language).post(
                    "/cadeau/prijs/", {"gift_code": "2222-3333"}, content_type="application/json"
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {"detail": tekst, "reason": "invalid"})

    def test_meldingen_volgen_de_actieve_taal_en_nl_blijft_gelijk(self) -> None:
        beide = GiftCredential(code="A", token="B")
        with translation.override("nl"):
            self.assertEqual(GiftQuoteError(GIFT_USED, "used").message, GIFT_USED)
        with translation.override("de"):
            fout = GiftQuoteError(GIFT_USED, "used")
            self.assertEqual(
                (fout.message, fout.reason),
                ("Dieser Gutscheincode wurde bereits verwendet.", "used"),
            )
            self.assertEqual(
                gift_input_errors(beide, fulfilment_type="delivery", recurring=False),
                {"gift_code": "Dieser Gutscheincode ist ungültig oder abgelaufen."},
            )
            self.assertEqual(
                gift_input_errors(
                    GiftCredential(code="A"), fulfilment_type="delivery", recurring=False
                ),
                {"fulfilment_type": "Ein Geschenkbrot kannst du nur abholen."},
            )
        with translation.override("fr"):
            serializer = GiftQuoteSerializer(data={})
            self.assertFalse(serializer.is_valid())
            self.assertEqual(serializer.errors["gift_code"], [ONGELDIG["fr"]])
        self.assertEqual(GIFT_INVALID, ONGELDIG["nl"])  # de bron blijft NL

    def test_betaalkeuze_en_mandje_volgen_de_paginataal(self) -> None:
        for language, regels in BETAALKEUZE.items():
            with self.subTest(language=language):
                response = self.client_in(language).get("/bestellen/")
                self.assertEqual(response.status_code, 200)
                html = " ".join(response.content.decode().split())
                html = re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))
                for regel in regels:
                    self.assertIn(regel, html)
