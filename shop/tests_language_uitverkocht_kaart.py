"""Kaart bij de dag als het mandje niet past, in vier talen (tekstbatch 49T028)."""

from __future__ import annotations

import gettext
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

BRON = Path(settings.BASE_DIR) / "static/js/webshop/checkout-uitverkocht.js"
VERWACHT = {
    "%(naam)s is op %(dag)s uitverkocht.": (
        "%(naam)s is sold out on %(dag)s.",
        "%(naam)s ist am %(dag)s ausverkauft.",
        "%(naam)s est épuisé le %(dag)s.",
    ),
    "Je mandje past niet helemaal op %(dag)s.": (
        "Not everything in your basket is available on %(dag)s.",
        "Am %(dag)s ist nicht alles aus deinem Warenkorb verfügbar.",
        "Votre panier n’est pas entièrement disponible le %(dag)s.",
    ),
    "Maak er %(aantal)s van": (
        "Change to %(aantal)s",
        "Auf %(aantal)s ändern",
        "Passer à %(aantal)s",
    ),
    "Haal %(naam)s uit je mandje": (
        "Remove %(naam)s from your basket",
        "%(naam)s aus dem Warenkorb nehmen",
        "Retirer %(naam)s du panier",
    ),
}
KAART = {
    "nl": ("Daar past je hele mandje.", "Andere dag kiezen"),
    "en": ("Everything in your basket is available then.", "Choose another day"),
    "de": ("Dann ist dein ganzer Warenkorb verfügbar.", "Anderen Tag wählen"),
    "fr": ("Tout votre panier est alors disponible.", "Choisir un autre jour"),
}


def _catalogus(taal: str) -> gettext.GNUTranslations:
    return gettext.translation(
        "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
    )


class UitverkochtKaartTalenTests(SimpleTestCase):
    def test_js_catalogus_in_vier_talen_nl_woordelijk(self) -> None:
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = _catalogus(taal)
            for msgid, vertalingen in VERWACHT.items():
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
        nl = _catalogus("nl")
        for msgid in VERWACHT:
            self.assertEqual(nl.gettext(msgid), msgid)

    def test_kaart_template_in_vier_talen(self) -> None:
        for taal, (sub, ander) in KAART.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = render_to_string("webshop/checkout/_uitverkocht_kaart.html", {})
                self.assertIn(f'<span class="uitverkocht-sub">{sub}</span>', html)
                self.assertIn(f'@click="andereDag()">{ander}</button>', html)

    def test_bron_gebruikt_hele_zinnen_en_intl(self) -> None:
        js = BRON.read_text(encoding="utf-8")
        self.assertIn("gettext('%(namen)s zijn op %(dag)s uitverkocht.')", js)
        self.assertIn("pgettext('dagen', 'en')", js)
        self.assertIn("inTaal(d) || DAGEN[d.getDay()]", js)
        self.assertNotIn("'Op ' + dag", js)
        self.assertNotIn("' uit je mandje'", js)
