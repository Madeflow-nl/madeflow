"""Dagvenster op de productpagina in vier talen (tekstbatch 46T022)."""

from __future__ import annotations

import gettext
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

BRON = Path(settings.BASE_DIR) / "static/js/webshop/winkel-dagvenster.js"
VERWACHT = {
    "Waar en wanneer haal je op?": (
        "Where and when will you collect?",
        "Wo und wann holst du ab?",
        "Où et quand retirez-vous votre commande ?",
    ),
    "Vers brood bakken we op bestelling. Kies een plek en een dag, dan gaat %(naam)s meteen "
    "in je mandje.": (
        "We bake fresh bread to order. Choose a place and a day, and %(naam)s goes straight "
        "into your basket.",
        "Frisches Brot backen wir auf Bestellung. Wähle einen Ort und einen Tag, dann kommt "
        "%(naam)s sofort in deinen Warenkorb.",
        "Nous cuisons le pain frais sur commande. Choisissez un lieu et un jour, et %(naam)s "
        "ira directement dans votre panier.",
    ),
    "Andere dag kiezen": ("Choose another day", "Anderen Tag wählen", "Choisir un autre jour"),
    "Sluiten": ("Close", "Schließen", "Fermer"),
    "Vorige maand": ("Previous month", "Vorheriger Monat", "Mois précédent"),
}


def _catalogus(taal: str) -> gettext.GNUTranslations:
    return gettext.translation(
        "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
    )


class DagvensterTalenTests(SimpleTestCase):
    def test_js_catalogus_in_vier_talen(self) -> None:
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = _catalogus(taal)
            for msgid, vertalingen in VERWACHT.items():
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
            self.assertEqual(catalogus.pgettext("dag", "Vol"), ("Full", "Voll", "Complet")[index])
        nl = _catalogus("nl")
        for msgid in VERWACHT:
            self.assertEqual(nl.gettext(msgid), msgid)

    def test_bron_gebruikt_hele_zinnen_en_intl(self) -> None:
        js = BRON.read_text(encoding="utf-8")
        self.assertIn("zin(gettext('Vers brood bakken we op bestelling.", js)
        self.assertIn("pgettext('dag', 'Vol')", js)
        self.assertIn("inTaal(d, { weekday: 'long', day: 'numeric', month: 'long' })", js)
        self.assertNotIn(".replace('{naam}'", js)
        self.assertNotIn("'Andere dag kiezen')", js.replace("gettext('Andere dag kiezen')", ""))
