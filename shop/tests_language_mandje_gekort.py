"""Melding boven het mandje na een dagwissel, in vier talen (tekstbatch 49T029)."""

from __future__ import annotations

import gettext
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

BRON = Path(settings.BASE_DIR) / "static/js/webshop/mandje-gekort.js"
VERWACHT = {
    "Op %(dag)s is %(naam)s op. We hebben het uit je mandje gehaald.": (
        "%(naam)s is sold out on %(dag)s. We have removed it from your basket.",
        "%(naam)s ist am %(dag)s ausverkauft. Wir haben es aus deinem Warenkorb genommen.",
        "%(naam)s est épuisé le %(dag)s. Nous l’avons retiré de votre panier.",
    ),
    "Op deze dag is er nog %(aantal)s %(naam)s. We hebben je aantal aangepast.": (
        "Only %(aantal)s left of %(naam)s on this day. We have adjusted your quantity.",
        "Von %(naam)s gibt es an diesem Tag nur noch %(aantal)s. Wir haben deine Anzahl angepasst.",
        "Pour %(naam)s, il n’en reste que %(aantal)s ce jour-là. Nous avons ajusté votre quantité.",
    ),
    "Toch liever %(dag)s": ("Prefer %(dag)s after all", "Doch lieber %(dag)s", "Plutôt le %(dag)s"),
    "%(naam)s is er niet op %(dag)s. Kies een andere dag.": (
        "%(naam)s isn’t available on %(dag)s. Please choose another day.",
        "%(naam)s gibt es am %(dag)s nicht. Bitte wähle einen anderen Tag.",
        "%(naam)s n’est pas disponible le %(dag)s. Choisissez un autre jour.",
    ),
}
SLUITEN = {
    "nl": "Melding sluiten",
    "en": "Close message",
    "de": "Meldung schließen",
    "fr": "Fermer le message",
}


def _catalogus(taal: str) -> gettext.GNUTranslations:
    return gettext.translation(
        "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
    )


class MandjeGekortTalenTests(SimpleTestCase):
    def test_js_catalogus_in_vier_talen_nl_woordelijk_fr_vous(self) -> None:
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = _catalogus(taal)
            for msgid, vertalingen in VERWACHT.items():
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
        nl = _catalogus("nl")
        for msgid in VERWACHT:
            self.assertEqual(nl.gettext(msgid), msgid)

    def test_sluitknop_in_vier_talen(self) -> None:
        for taal, label in SLUITEN.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = render_to_string("webshop/products/_mandje_gekort.html", {})
                self.assertIn(f'aria-label="{label}"', html)

    def test_bron_gebruikt_hele_zinnen_en_intl(self) -> None:
        js = BRON.read_text(encoding="utf-8")
        self.assertIn("gettext('Toch liever %(dag)s')", js)
        self.assertIn("CartAvailability.formatDaysTaal(d)", js)
        self.assertIn("inTaal(d) || DAGEN[d.getDay()]", js)
        self.assertNotIn("'Op ' + dag", js)
        self.assertNotIn(".replace('{naam}'", js)
        self.assertNotIn("|| 'deze dag'", js)
