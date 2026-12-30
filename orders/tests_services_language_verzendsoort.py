"""Verzendreden in mand en checkout en de deurmelding in vier talen (75T008).

`bepaal_verzending` geeft de reden in de actieve taal (de verzendquote-API draait in de taal
van de klant); `deur-post.js` haalt zin en meervoud uit de JS-catalogus. NL woordelijk gelijk.
"""

from __future__ import annotations

import gettext
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.utils import translation

from orders.tests_services_verzendsoort import BAKPOEDER, MEEL, _bepaal, koffie

TALEN = ("nl", "en", "de", "fr")
REDENEN = {
    "past": (
        [koffie(2)],
        "Past door de brievenbus|Fits through the letterbox|Passt durch den Briefkasten|"
        "Tient dans la boîte aux lettres",
    ),
    "te_veel": (
        [koffie(3)],
        "Te veel voor de brievenbus|Too much for the letterbox|Zu viel für den Briefkasten|"
        "Trop volumineux pour la boîte aux lettres",
    ),
    "te_zwaar": (
        [BAKPOEDER],
        "Te zwaar voor de brievenbus|Too heavy for the letterbox|Zu schwer für den Briefkasten|"
        "Trop lourd pour la boîte aux lettres",
    ),
    "product": (
        [koffie(1), MEEL],
        "Met Meel 1 kg wordt het een pakket|With Meel 1 kg it becomes a parcel|"
        "Mit Meel 1 kg wird es ein Paket|Avec Meel 1 kg, cela devient un colis",
    ),
}
EEN = "%(namen)s is uit je mandje gehaald: vers brood versturen we niet. Je andere spullen staan er nog."
MEER = "%(namen)s zijn uit je mandje gehaald: vers brood versturen we niet. Je andere spullen staan er nog."
DEUR = {
    "de": (
        "%(namen)s wurde aus deinem Warenkorb entfernt: Frisches Brot verschicken wir nicht.",
        "%(namen)s wurden aus deinem Warenkorb entfernt: Frisches Brot verschicken wir nicht.",
    ),
    "fr": (
        "%(namen)s a été retiré de votre panier : nous n’expédions pas de pain frais.",
        "%(namen)s ont été retirés de votre panier : nous n’expédions pas de pain frais.",
    ),
}


class VerzendredenTaalTests(SimpleTestCase):
    def test_reden_in_de_actieve_taal(self) -> None:
        for geval, (regels, zinnen) in REDENEN.items():
            for index, taal in enumerate(TALEN):
                with self.subTest(geval=geval, taal=taal), translation.override(taal):
                    self.assertEqual(_bepaal(regels).reden, zinnen.split("|")[index])

    def test_deurmelding_via_de_catalogus(self) -> None:
        bron = (Path(settings.BASE_DIR) / "static/js/webshop/deur-post.js").read_text("utf-8")
        self.assertIn(f"'{EEN}',\n      '{MEER}',", bron)
        self.assertIn("gettext('Brood')", bron)
        self.assertNotIn("' zijn' : ' is'", bron)
        for taal, (een, meer) in DEUR.items():
            map_ = Path(settings.BASE_DIR) / "locale"
            catalogus = gettext.translation("djangojs", localedir=map_, languages=[taal])
            with self.subTest(taal=taal):
                self.assertTrue(catalogus.ngettext(EEN, MEER, 1).startswith(een))
                self.assertTrue(catalogus.ngettext(EEN, MEER, 2).startswith(meer))
                self.assertNotEqual(catalogus.gettext("Brood"), "Brood")
