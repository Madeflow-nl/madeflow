"""Winkeloverzicht, categoriepagina en zoekbalk van het website-thema in de paginataal (COMMIT_46T027).

Dezelfde msgids als het webshopjasje (46T026) plus "Alles in …", de placeholder van de
zoekbalk en de suggesties van winkel-zoeksuggesties.js uit de JS-catalogus. Categorie- en
productnamen letterlijk; NL woordelijk gelijk.
"""

from __future__ import annotations

import gettext
from pathlib import Path
from unittest.mock import patch

from django.conf import settings

from shop import tests_language_winkeloverzicht as jasje

THEMA = {
    "nl": (
        "<h1>Winkel</h1>",
        ">Alles in Meel &amp; bloem</a>",
        "vanaf € 3,75",
        'placeholder="Zoek op meel, noten, rijsmandje…"',
        ">Zoek in de winkel</span>",
    ),
    "en": (
        'aria-label="Breadcrumb"',
        "<h1>Shop</h1>",
        ">Everything in Meel &amp; bloem</a>",
        "from €3.75",
        'placeholder="Search for flour, nuts, proofing baskets…"',
        'aria-label="Suggestions"',
    ),
    "de": ("<h1>Shop</h1>", ">Alles in Meel &amp; bloem</a>", "ab 3,75 €"),
    "fr": ("<h1>Boutique</h1>", ">Tout dans Meel &amp; bloem</a>", "à partir de 3,75 €"),
}

JS = Path(settings.BASE_DIR) / "static/js/webshop/winkel-zoeksuggesties.js"
JS_VERWACHT = {
    "Waar ben je naar op zoek?": (
        "What are you looking for?",
        "Wonach suchst du?",
        "Que cherchez-vous ?",
    ),
    "prijs volgt": ("price to follow", "Preis folgt", "prix à venir"),
    "Bedoel je %(woord)s?": (
        "Did you mean %(woord)s?",
        "Meintest du %(woord)s?",
        "Vouliez-vous dire %(woord)s\u00a0?",
    ),
    'Ik vind niets voor "%(zoekterm)s". Misschien heet het hier anders.': (
        'I can’t find anything for "%(zoekterm)s". Maybe it has a different name here.',
        'Ich finde nichts zu "%(zoekterm)s". Vielleicht heißt es hier anders.',
        "Je ne trouve rien pour « %(zoekterm)s ». Peut-être que cela porte un autre nom ici.",
    ),
}


class WinkelThemaTalenTests(jasje.WinkeloverzichtTalenTests):
    test_webshopjasje_overzicht = None  # type: ignore[assignment]
    test_webshopjasje_categorie_met_paginas = None  # type: ignore[assignment]

    def test_thema_overzicht_categorie_en_zoekbalk(self) -> None:
        self.tenant.winkel_weergave = "rijen"
        self.tenant.save()
        with patch("shop.views.winkel.in_webshopjasje", return_value=False):
            for taal, teksten in THEMA.items():
                html = self.html(taal, "/winkel/") + self.html(taal, f"/winkel/{self.meel.slug}/")
                for tekst in teksten:
                    with self.subTest(taal=taal, tekst=tekst):
                        self.assertIn(tekst, html)
            with patch("shop.services.winkeloverzicht.PER_PAGINA", 2):
                html = self.html("de", f"/winkel/{self.meel.slug}/", pagina="3")
        for tekst in ('aria-label="Seiten"', ">Zurück</a>", "<span>Seite 3 von 3</span>"):
            self.assertIn(tekst, html)

    def test_suggesties_via_de_js_catalogus(self) -> None:
        bron = JS.read_text(encoding="utf-8")
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = gettext.translation(
                "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
            )
            for msgid, vertalingen in JS_VERWACHT.items():
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertIn(f"gettext('{msgid}')", bron)
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
        self.assertNotIn("'Bedoel je '", bron)
