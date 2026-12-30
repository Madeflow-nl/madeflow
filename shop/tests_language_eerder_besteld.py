""""Eerder besteld" en de laadfouten van de winkel in de paginataal (COMMIT_46T030).

Knop, kop en link uit de django-catalogus; subregel ("%(aantal)s keer besteld", "Uitverkocht"),
het label van het plusje en de laadfouten van products-page.js uit de JS-catalogus.
"""

from __future__ import annotations

import gettext
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from django.utils import translation

STATIC = Path(settings.BASE_DIR) / "static/js/webshop"
KNOP = {
    "nl": ("Eerder besteld", 'aria-label="Eerder door jou besteld"', "Al je bestellingen"),
    "en": ("Ordered before", 'aria-label="What you ordered before"', "All your orders"),
    "de": ("Schon bestellt", "Von dir schon bestellt", "Alle deine Bestellungen"),
    "fr": ("Déjà commandé", "Déjà commandé par vous", "Toutes vos commandes"),
}
JS = {
    "eerder-besteld.js": {
        "Uitverkocht": ("Sold out", "Ausverkauft", "Épuisé"),
        "%(naam)s in je mandje": (
            "%(naam)s in your basket",
            "%(naam)s im Warenkorb",
            "%(naam)s dans votre panier",
        ),
    },
    "products-page.js": {
        "Kon producten niet laden": (
            "Could not load the products",
            "Die Produkte konnten nicht geladen werden",
            "Impossible de charger les produits",
        ),
        "Er ging iets mis bij het laden": (
            "Something went wrong while loading",
            "Beim Laden ist etwas schiefgelaufen",
            "Un problème est survenu lors du chargement",
        ),
        "Kies een formaat": ("Choose a size", "Größe wählen", "Choisissez un format"),
    },
}


@override_settings(ROOT_URLCONF="shop.urls")
class EerderBesteldTalenTests(SimpleTestCase):
    def test_knop_kop_en_link(self) -> None:
        for taal, teksten in KNOP.items():
            with translation.override(taal):
                html = render_to_string(
                    "webshop/includes/_eerder_besteld.html", {"winkel": {"tekst_even_op": ""}}
                )
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)
            self.assertIn(':aria-label="plusLabel(r)"', html)

    def test_js_via_de_catalogus(self) -> None:
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = gettext.translation(
                "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
            )
            for bestand, teksten in JS.items():
                bron = (STATIC / bestand).read_text(encoding="utf-8")
                for msgid, vertalingen in teksten.items():
                    with self.subTest(taal=taal, msgid=msgid):
                        self.assertIn(f"gettext('{msgid}')", bron)
                        self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
            keer = catalogus.ngettext("%(aantal)s keer besteld", "%(aantal)s keer besteld", 2)
            self.assertEqual(
                keer,
                ("Ordered %(aantal)s times", "%(aantal)s Mal bestellt", "Commandé %(aantal)s fois")[
                    index
                ],
            )
