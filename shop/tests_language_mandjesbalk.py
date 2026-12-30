"""Mandjesbalk en lade van de productenpagina in vier talen (tekstbatch 49T003)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

# Vaste teksten zoals ze in de HTML staan; zinnen voor Alpine zitten escapejs'ed in de expressie.
REGELS = {
    "nl": (
        'x-text="CartAvailability.aantalArtikelen(itemCount)"',
        '<p class="cart-drawer-title">Je bestelling</p>',
        "item.is_digitaal ? 'Gratis, per mail' : '%(prijs)s/stuk'.split('%(prijs)s')",
        "✓ Gratis verzending!",
        "'Nog %(bedrag)s tot gratis verzending'.split('%(bedrag)s')",
        "<span>Totaal</span>",
        ">Afrekenen</a>",
        ">Gratis download</span>",
    ),
    "en": (
        '<p class="cart-drawer-title">Your order</p>',
        "item.is_digitaal ? 'Free, by email' : '%(prijs)s each'.split('%(prijs)s')",
        "item.is_digitaal ? 'Free' : formatPrice(lineTotal(item))",
        "✓ Free shipping!",
        "'%(bedrag)s more for free shipping'.split('%(bedrag)s')",
        "<span>Total</span>",
        ">Free download</span>",
    ),
    "de": (
        '<p class="cart-drawer-title">Deine Bestellung</p>',
        ">Kostenloser Download</span>",
    ),
    "fr": (
        '<p class="cart-drawer-title">Votre commande</p>',
        ">Téléchargement gratuit</span>",
    ),
}

AFHALEN = {
    "nl": "Gratis afhalen · bezorging v.a. € 3,95",
    "en": "Free collection · delivery from € 3,95",
    "fr": "Retrait gratuit · livraison dès € 3,95",
}


@override_settings(ALLOWED_HOSTS=["*"])
class MandjesbalkLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.webshop_dag_vooraf = False
        self.tenant.save()
        cache.clear()

    def html(self, language: str, **params: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/assortiment/", params, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_vaste_teksten_volgen_de_taal(self) -> None:
        for language, regels in REGELS.items():
            with self.subTest(language=language):
                html = self.html(language)
                for regel in regels:
                    self.assertIn(regel, html)

    def test_afhaalregel_met_bedrag_als_hele_zin(self) -> None:
        from django.template import Context, Template
        from django.utils import translation

        bron = (
            "{% load i18n %}{% blocktranslate trimmed with bedrag=b %}"
            "Gratis afhalen · bezorging v.a. {{ bedrag }}{% endblocktranslate %}"
        )
        for taal, verwacht in AFHALEN.items():
            with translation.override(taal):
                self.assertEqual(Template(bron).render(Context({"b": "€ 3,95"})), verwacht)
        with translation.override("de"):
            uit = Template(
                '{% load i18n %}{% translate "Verzendkosten bij afrekenen" %}|'
                '{% translate "Verder winkelen" %}'
            ).render(Context())
        self.assertEqual(uit, "Versandkosten beim Bezahlen|Weiter einkaufen")
