"""Betaalblok van de checkout in vier talen (tekstbatch 49T011).

De teksten over een vaste bestelling met incasso: 49T042 (``tests_language_checkout_incassoblok``).
"""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

REGELS = {
    "nl": (
        "alleenRecepten ? 'Bestellen' : 'Betalen'\">Betalen</span>",
        "<p>Je bestelling is pas geplaatst als je de volgende stap hebt afgerond.</p>",
        '<p class="checkout-pay-context-lead">Je hoeft niets te betalen.</p>',
        "<p>Controleer je gegevens. Je cadeau is besteld zodra je op de knop drukt.</p>",
        "Geen betaalwijze beschikbaar voor deze bestelling.</p>",
        "Neem contact op met de bakkerij.</p>",
        "'Veilig betalen met Bitcoin of via Mollie' : 'Veilig betalen via Mollie'\">Veilig betalen via Mollie</span>",
        '<div class="pay-trust-sub">Je gegevens worden versleuteld verzonden</div>',
    ),
    "en": (
        "alleenRecepten ? 'Place order' : 'Payment'\">Payment</span>",
        "<p>Your order is only placed once you have completed the next step.</p>",
        '<p class="checkout-pay-context-lead">You don’t need to pay anything.</p>',
        "<p>Check your details. You will receive each recipe in a separate email as soon as you press the button.</p>",
        "No payment method is available for this order.</p>",
        "'Pay securely with Bitcoin or via Mollie' : 'Pay securely via Mollie'\">Pay securely via Mollie</span>",
        '<div class="pay-trust-sub">Your details are sent encrypted</div>',
    ),
    "de": (
        "alleenRecepten ? 'Bestellen' : 'Bezahlen'\">Bezahlen</span>",
        "<p>Prüfe deine Angaben. Dein Geschenkbrötchen ist bestellt, sobald du auf den Knopf drückst.</p>",
        "Wende dich bitte an die Bäckerei.</p>",
    ),
    "fr": (
        "alleenRecepten ? 'Commander' : 'Paiement'\">Paiement</span>",
        '<p class="checkout-pay-context-lead">Vous n’avez rien à payer.</p>',
        '<div class="pay-trust-sub">Vos données sont transmises de manière chiffrée</div>',
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class _BetaalblokBasis(TwoTenantTestCase):
    """De checkoutpagina in een taal, platgeslagen (ook voor 49T042)."""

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
        html = re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))
        return html.replace("&#x27;", "'").replace("\\u0027", "'").replace("\\u2019", "’")


class CheckoutBetaalblokLanguageTests(_BetaalblokBasis):
    def test_betaalblok_volgt_de_taal(self) -> None:
        for language, regels in REGELS.items():
            with self.subTest(language=language):
                html = self.html(language)
                for regel in regels:
                    self.assertIn(regel, html)
