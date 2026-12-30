"""Samenvatting en totalen van de checkout in vier talen (tekstbatch 49T008)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

# Zinnen voor Alpine staan escapejs'ed in de expressie; losse teksten als HTML.
REGELS = {
    "nl": (
        "<span>Subtotaal</span>",
        "'Gratis afhalen' : (freeShipping ? 'Gratis verzending' : 'Verzendkosten')",
        "|| '€ 0,00') : (verzendkostenOnbekend ? 'Volgt' : formatPrice(shippingCost))",
        "<span>Toeslag kleine bestelling</span>",
        "<span>Waarvan btw (indicatie)</span>",
        "<span>Totaal</span>",
        "'Het minimale bestelbedrag is %(bedrag)s.'.split('%(bedrag)s')",
        "Los eerst je mandje op om af te rekenen.</p>",
        '<span x-show="submitting">Even geduld...</span>',
        "'Nog %(bedrag)s tot gratis verzending'.split('%(bedrag)s')",
        "'%(prijs)s/stuk'.split('%(prijs)s')",
        "'+%(prijs)s per stuk'.split('%(prijs)s')",
        'title="Verwijderen">',
        "CalendarUtils.formatKortLabelTaal(selectedDate) + ' - ' + locName",
    ),
    "en": (
        "<span>Subtotal</span>",
        "'Free collection' : (freeShipping ? 'Free shipping' : 'Shipping')",
        "(verzendkostenOnbekend ? 'To follow' : formatPrice(shippingCost))",
        "<span>Of which VAT (estimate)</span>",
        "'The minimum order amount is %(bedrag)s.'.split('%(bedrag)s')",
        "Sort out your basket first to check out.</p>",
        "'%(prijs)s each'.split('%(prijs)s')",
    ),
    "de": (
        "<span>Zwischensumme</span>",
        "<span>Zuschlag für Kleinbestellungen</span>",
        "'Der Mindestbestellwert beträgt %(bedrag)s.'.split('%(bedrag)s')",
    ),
    "fr": (
        "<span>Sous-total</span>",
        "<span>Dont TVA (indicatif)</span>",
        "'Le montant minimum de commande est de %(bedrag)s.'.split('%(bedrag)s')",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutSamenvattingLanguageTests(TwoTenantTestCase):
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
        return html.replace("&#x27;", "'").replace("\\u0027", "'")

    def test_vaste_teksten_volgen_de_taal(self) -> None:
        for language, regels in REGELS.items():
            with self.subTest(language=language):
                html = self.html(language)
                for regel in regels:
                    self.assertIn(regel, html)

    def test_geen_vaste_nl_dagnamen_meer_in_de_samenvatting(self) -> None:
        self.assertNotIn("['zo','ma','di','wo','do','vr','za']", self.html("en"))
