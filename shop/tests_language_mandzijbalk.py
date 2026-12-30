"""Mandzijbalk van de productenpagina in vier talen (tekstbatches 46T014, 46T015)."""

from __future__ import annotations

import re
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

# Vaste teksten zoals ze in de HTML staan; zinnen voor Alpine zitten escapejs'ed in de expressie.
REGELS = {
    "nl": (
        '<p class="sidebar-title">Je bestelling</p>',
        "<span>Deze producten kunnen niet op dezelfde dag worden afgehaald.",
        '<p class="sidebar-leeg__titel">Je mandje is nog leeg</p>',
        "Kies iets uit de winkel. Je ziet je bestelling hier meteen verschijnen",
        'title="Verwijderen"',
        "'Alleen op %(dagen)s'.split('%(dagen)s')",
        '<span class="item-custom-text-label">Tekst:</span>',
        "'+%(prijs)s per stuk'.split('%(prijs)s')",
        "item.is_digitaal ? 'Gratis, per mail' : '%(prijs)s/stuk'.split('%(prijs)s')",
        "item.is_digitaal ? 'Gratis' : formatPrice(lineTotal(item))",
        "✓ Gratis verzending!",
        "'Nog %(bedrag)s tot gratis verzending'.split('%(bedrag)s')",
    ),
    "en": (
        '<p class="sidebar-title">Your order</p>',
        "<span>These products cannot be collected on the same day.",
        '<p class="sidebar-leeg__titel">Your basket is still empty</p>',
        "Choose something from the shop.",
        'title="Remove"',
        "'Only on %(dagen)s'.split('%(dagen)s')",
        '<span class="item-custom-text-label">Text:</span>',
        "'+%(prijs)s each'.split('%(prijs)s')",
        "item.is_digitaal ? 'Free, by email' : '%(prijs)s each'.split('%(prijs)s')",
        "item.is_digitaal ? 'Free' : formatPrice(lineTotal(item))",
        "✓ Free shipping!",
        "'%(bedrag)s more for free shipping'.split('%(bedrag)s')",
    ),
    "de": (
        '<p class="sidebar-title">Deine Bestellung</p>',
        'title="Entfernen"',
        "'Nur am %(dagen)s'.split('%(dagen)s')",
        "'%(prijs)s/Stück'.split('%(prijs)s')",
        "✓ Kostenloser Versand!",
    ),
    "fr": (
        '<p class="sidebar-title">Votre commande</p>',
        'title="Retirer"',
        '<span class="item-custom-text-label">Texte :</span>',
        "✓ Livraison gratuite !",
    ),
}

# Totaal en afrekenen staan er altijd; de verzendregel volgt de modus (46T015).
TOTAAL = {
    "nl": ("<span>Totaal</span>", ">Afrekenen</a>", "Gratis download, per mail"),
    "en": ("<span>Total</span>", ">Checkout</a>", "Free download, by email"),
    "de": ("<span>Summe</span>", ">Zur Kasse</a>", "Kostenloser Download, per E-Mail"),
    "fr": ("<span>Total</span>", ">Passer la commande</a>", "Téléchargement gratuit, par e-mail"),
}
# Het bedrag volgt de paginataal (49T012); NL blijft "€\u00a03,95".
VERZENDREGEL = {
    "pickup_and_delivery": {
        "nl": "Gratis afhalen · bezorging vanaf €\u00a03,95",
        "en": "Free collection · delivery from €3.95",
        "de": "Kostenlos abholen · Lieferung ab 3,95\u00a0€",
        "fr": "Retrait gratuit · livraison dès 3,95\u00a0€",
    },
    "delivery_only": {
        "nl": "Bezorging vanaf €\u00a03,95",
        "en": "Delivery from €3.95",
        "de": "Lieferung ab 3,95\u00a0€",
        "fr": "Livraison dès 3,95\u00a0€",
    },
    "pickup_only": {
        "nl": "Gratis afhalen",
        "en": "Free collection",
        "de": "Kostenlos abholen",
        "fr": "Retrait gratuit",
    },
}


@override_settings(ALLOWED_HOSTS=["*"])
class MandzijbalkLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.webshop_dag_vooraf = False
        self.tenant.website_theme_enabled = False
        self.tenant.winkel_weergave = "rijen"
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save()
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        # Alleen gewone witruimte samenvoegen; de Franse niet-afbreekbare spatie blijft staan.
        return re.sub(r"[ \t\r\n]+", " ", response.content.decode())

    def test_sidebar_lines_follow_language(self) -> None:
        for language, texts in REGELS.items():
            with self.subTest(language=language):
                html = self.html(language)
                for text in texts:
                    self.assertIn(text, html)
                # Dagen bij een botsend product in de paginataal, nooit de vaste NL-dagnamen.
                self.assertIn("CartAvailability.formatDaysTaal(p.available_days)", html)

    def test_total_shipping_line_and_checkout_follow_language(self) -> None:
        fee = SimpleNamespace(price=Decimal("3.95"))
        with mock.patch("shop.views.checkout.shipping_fee_for_display", return_value=fee):
            for modus, regels in VERZENDREGEL.items():
                self.tenant.fulfilment_mode = modus
                self.tenant.save()
                cache.clear()
                for language, regel in regels.items():
                    with self.subTest(modus=modus, language=language):
                        html = self.html(language)
                        self.assertIn(regel, html)
                        for text in TOTAAL[language]:
                            self.assertIn(text, html)

    def test_post_without_day_line_follows_language(self) -> None:
        verwacht = {
            "nl": ("Gratis afhalen · per post vanaf € 4,95", "Verzendkosten worden bij het"),
            "en": ("Free collection · by post from € 4,95", "Shipping costs are calculated"),
            "de": ("Kostenlos abholen · per Post ab € 4,95", "Die Versandkosten werden"),
            "fr": ("Retrait gratuit · par la poste dès € 4,95", "Les frais de livraison sont"),
        }
        with (
            mock.patch("shop.views.checkout._post_zonder_dag", return_value=True),
            mock.patch("shop.views.checkout._post_vanaf_display", return_value="€ 4,95"),
        ):
            for language, texts in verwacht.items():
                with self.subTest(language=language):
                    html = self.html(language)
                    for text in texts:
                        self.assertIn(text, html)
            self.tenant.fulfilment_mode = "delivery_only"
            self.tenant.save()
            cache.clear()
            self.assertIn("By post from € 4,95", self.html("en"))

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("en")
        self.assertIn('<p class="sidebar-title">Je bestelling</p>', html)
        self.assertNotIn("Your order", html)
