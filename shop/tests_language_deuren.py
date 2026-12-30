"""Deurbalk en deuren in vier talen (tekstbatch 26T008)."""

from __future__ import annotations

from django.template.loader import render_to_string
from django.test import override_settings
from django.utils import translation

from core.test_base import MadeFlowTestCase

DEURBALK = {
    "post": {
        "nl": ("Brood bestellen?", "Vers brood kun je alleen afhalen.", "Klik hier om brood"),
        "en": (
            "Ordering bread?",
            "Fresh bread is for collection only.",
            "Click here to order bread",
        ),
        "de": ("Brot bestellen?", "Frisches Brot kannst du nur abholen.", "Hier klicken, um Brot"),
        "fr": (
            "Commander du pain ?",
            "uniquement à retirer sur place.",
            "Cliquez ici pour commander",
        ),
    },
    "ophalen": {
        "nl": ("Alleen meel of bakspullen?", "laten bezorgen per post.", "voor meel en bakspullen"),
        "en": (
            "Just flour or baking supplies?",
            "delivered to your home by post.",
            "for flour and",
        ),
        "de": (
            "Nur Mehl oder Backzubehör?",
            "per Post nach Hause schicken",
            "für Mehl und Backzubehör",
        ),
        "fr": ("Seulement de la farine", "chez vous par la poste.", "pour la farine et les"),
    },
}
DEUREN = {
    "nl": (
        '<h2 class="deur-titel">Brood</h2>',
        "Meel &amp; bakspullen",
        "Brood bestellen<",
        "Naar de winkel",
    ),
    "en": (
        '<h2 class="deur-titel">Bread</h2>',
        "Flour &amp; baking supplies",
        "Order bread<",
        "Go to the shop",
    ),
    "de": (
        '<h2 class="deur-titel">Brot</h2>',
        "Mehl &amp; Backzubehör",
        "Brot bestellen<",
        "Zum Shop",
    ),
    "fr": (
        '<h2 class="deur-titel">Pain</h2>',
        "Farine et articles de pâtisserie",
        "Commander du pain<",
        "Aller à la boutique",
    ),
}


@override_settings(ROOT_URLCONF="shop.urls")
class DeurenLanguageTests(MadeFlowTestCase):
    def render(self, template: str, language: str, **context: object) -> str:
        context.setdefault("deur_fotos", {"brood": "/b.jpg?a=1&b=2", "winkel": ""})
        with translation.override(language):
            html = render_to_string(f"webshop/includes/{template}.html", context)
        return " ".join(html.split())

    def test_deurbalk_follows_language_for_both_doors(self) -> None:
        for deur, talen in DEURBALK.items():
            for language, texts in talen.items():
                with self.subTest(deur=deur, language=language):
                    html = self.render("_deurbalk", language, deur=deur)
                    for text in texts:
                        self.assertIn(text, html)

    def test_deuren_follow_language_and_photo_url_stays_escaped(self) -> None:
        for language, texts in DEUREN.items():
            with self.subTest(language=language):
                html = self.render("_deuren", language)
                for text in texts:
                    self.assertIn(text, html)
                self.assertIn('src="/b.jpg?a=1&amp;b=2"', html)
