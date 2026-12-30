"""Redenen in de kalender en terugvalnamen van het mandje in vier talen (tekstbatch 49T030)."""

from __future__ import annotations

import gettext
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

JS = Path(settings.BASE_DIR) / "static/js/webshop"
VERWACHT = {
    "%(naam)s: te bestellen vanaf %(datum)s": (
        "%(naam)s: can be ordered from %(datum)s",
        "%(naam)s: bestellbar ab dem %(datum)s",
        "%(naam)s : à commander à partir du %(datum)s",
    ),
    "%(naam)s: alleen op %(dagen)s": (
        "%(naam)s: only on %(dagen)s",
        "%(naam)s: nur am %(dagen)s",
        "%(naam)s : uniquement le %(dagen)s",
    ),
    "Extra open: %(van)s-%(tot)s": (
        "Extra opening: %(van)s-%(tot)s",
        "Zusätzlich geöffnet: %(van)s-%(tot)s",
        "Ouverture exceptionnelle : %(van)s-%(tot)s",
    ),
    "Cadeau": ("Gift", "Geschenk", "Cadeau"),
    "Product": ("Product", "Produkt", "Produit"),
}


def _catalogus(taal: str) -> gettext.GNUTranslations:
    return gettext.translation(
        "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
    )


class BeschikbaarheidRedenenTalenTests(SimpleTestCase):
    def test_js_catalogus_in_vier_talen_nl_woordelijk(self) -> None:
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = _catalogus(taal)
            for msgid, vertalingen in VERWACHT.items():
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
            self.assertEqual(
                catalogus.pgettext("dag", "Gesloten"), ("Closed", "Geschlossen", "Fermé")[index]
            )
        nl = _catalogus("nl")
        for msgid in VERWACHT:
            self.assertEqual(nl.gettext(msgid), msgid)
        self.assertEqual(nl.pgettext("dag", "Gesloten"), "Gesloten")

    def test_bron_gebruikt_hele_zinnen(self) -> None:
        beschikbaar = (JS / "cart-availability.js").read_text(encoding="utf-8")
        self.assertIn("gettext('%(naam)s: alleen op %(dagen)s')", beschikbaar)
        self.assertIn("formatDaysTaal(days)", beschikbaar)
        self.assertIn("reason: pgettext('dag', 'Vol')", beschikbaar)
        self.assertNotIn("': alleen op '", beschikbaar)
        self.assertNotIn("|| 'Cadeau'", beschikbaar)
        kalender = (JS / "calendar-utils.js").read_text(encoding="utf-8")
        self.assertIn("pgettext('dag', 'Gesloten')", kalender)
        self.assertNotIn("'Extra open: ' +", kalender)
