"""Groet, kop afhaallocatie en loginfout van de bestelstart in vier talen (tekstbatch 49T023)."""

from __future__ import annotations

import gettext
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

BRON = Path(settings.BASE_DIR) / "static/js/webshop/order-landing.js"
TEMPLATE = Path(settings.BASE_DIR) / "templates/webshop/order_landing.html"
VERWACHT = {
    "Hoi %(naam)s!": ("Hi %(naam)s!", "Hallo %(naam)s!", "Bonjour %(naam)s !"),
    "Goedemorgen!": ("Good morning!", "Guten Morgen!", "Bonjour !"),
    "Goedenavond!": ("Good evening!", "Guten Abend!", "Bonsoir !"),
    "Waar wil je afhalen?": (
        "Where would you like to collect?",
        "Wo möchtest du abholen?",
        "Où souhaitez-vous retirer votre commande ?",
    ),
    "Afhaallocatie": ("Collection point", "Abholort", "Point de retrait"),
    "Onjuist e-mailadres of wachtwoord.": (
        "Incorrect email address or password.",
        "E-Mail-Adresse oder Passwort falsch.",
        "Adresse e-mail ou mot de passe incorrect.",
    ),
}


class BestelstartJsTalenTests(SimpleTestCase):
    def test_js_catalogus_in_vier_talen(self) -> None:
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = gettext.translation(
                "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
            )
            for msgid, vertalingen in VERWACHT.items():
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
        nl = gettext.translation(
            "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=["nl"]
        )
        for msgid in VERWACHT:
            self.assertEqual(nl.gettext(msgid), msgid)

    def test_bron_gebruikt_hele_zinnen_uit_de_catalogus(self) -> None:
        js = BRON.read_text(encoding="utf-8")
        self.assertIn("zin(gettext('Hoi %(naam)s!'), { naam: name })", js)
        self.assertIn("gettext('Afhaallocatie') : gettext('Waar wil je afhalen?')", js)
        self.assertNotIn("'Hoi ' + name", js)
        self.assertNotIn("return 'Goedenavond!'", js)
        self.assertIn('x-text="locKop"', TEMPLATE.read_text(encoding="utf-8"))
