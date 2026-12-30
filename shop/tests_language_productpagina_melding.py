"""Melding onder de knop en kiloprijs op de productpagina in vier talen (tekstbatch 46T023)."""

from __future__ import annotations

import gettext
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.utils import translation

from shop.services.winkeloverzicht import kaarten
from shop.tests_services_winkeloverzicht import WinkeloverzichtTests

BRON = Path(settings.BASE_DIR) / "static/js/webshop/winkel-product.js"
VERWACHT = {
    "%(naam)s zit in je mandje voor %(dag)s, ophalen bij %(plek)s.": (
        "%(naam)s is in your basket for %(dag)s, to collect at %(plek)s.",
        "%(naam)s liegt in deinem Warenkorb für %(dag)s, abholen bei %(plek)s.",
        "%(naam)s est dans votre panier pour le %(dag)s, retrait chez %(plek)s.",
    ),
    "Op %(dag)s is %(naam)s niet te bestellen. Kies een andere dag.": (
        "%(naam)s can’t be ordered on %(dag)s. Please choose another day.",
        "Am %(dag)s ist %(naam)s nicht bestellbar. Bitte wähle einen anderen Tag.",
        "%(naam)s ne peut pas être commandé le %(dag)s. Choisissez un autre jour.",
    ),
    "Andere dag": ("Another day", "Anderer Tag", "Autre jour"),
}


class MeldingTalenTests(SimpleTestCase):
    def test_js_catalogus_in_vier_talen(self) -> None:
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = gettext.translation(
                "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
            )
            for msgid, vertalingen in VERWACHT.items():
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])

    def test_bron_gebruikt_hele_zinnen(self) -> None:
        js = BRON.read_text(encoding="utf-8")
        self.assertIn("zin(gettext('%(naam)s zit in je mandje.'), { naam: item.name })", js)
        self.assertNotIn(".replace('{naam}'", js)


class KiloprijsTalenTests(TestCase):
    setUp = WinkeloverzichtTests.setUp
    _product = WinkeloverzichtTests._product

    def test_kiloprijs_in_de_paginataal_nl_ongewijzigd(self) -> None:
        verwacht = {
            "nl": "1 kg · € 3,75/kg",
            "en": "1 kg · €3.75/kg",
            "de": "1 kg · 3,75\u00a0€/kg",
            "fr": "1 kg · 3,75\u00a0€/kg",
        }
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                [kaart] = kaarten(self.tenant, [self.lennox])  # type: ignore[attr-defined]
                self.assertEqual(kaart.kilo, tekst)
