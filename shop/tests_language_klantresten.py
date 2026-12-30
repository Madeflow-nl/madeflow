"""Laatste zichtbare klantresten in vier talen (tekstbatch 49T050).

Soort locatie op de afhaaltegel (bestelstart en datumbalk) en de prijs per stuk in de
mandjelade van de checkout. NL woordelijk gelijk aan de oude bron.
"""

from __future__ import annotations

import gettext
from pathlib import Path
from typing import Any, cast

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation
from django.utils.translation import trans_real

BASIS = Path(settings.BASE_DIR)
NL_OUD = "{ shop: 'Winkel', market: 'Markt', reseller: 'Afhaalpunt', other: 'Locatie' }[loc.type] || loc.type"
SOORTEN = {
    "en": "{ shop: 'Shop', market: 'Market', reseller: 'Collection point', other: 'Location' }",
    "de": "{ shop: 'Laden', market: 'Markt', reseller: 'Abholstelle', other: 'Standort' }",
    "fr": "{ shop: 'Boutique', market: 'Marché', reseller: 'Point de retrait', other: 'Lieu' }",
}
STUK = {
    "nl": "%(prijs)s/stuk",
    "en": "%(prijs)s each",
    "de": "%(prijs)s/Stück",
    "fr": "%(prijs)s/pièce",
}


class LocatieTegelTalenTests(SimpleTestCase):
    def _tegel(self, taal: str) -> str:
        with translation.override(taal):
            return render_to_string("webshop/includes/_location_tile.html")

    def test_nl_woordelijk_de_oude_uitdrukking(self) -> None:
        self.assertIn(f'x-text="{NL_OUD}"', self._tegel("nl"))

    def test_soort_locatie_in_de_paginataal(self) -> None:
        for taal, soorten in SOORTEN.items():
            with self.subTest(taal=taal):
                html = self._tegel(taal)
                self.assertIn(f'x-text="{soorten}[loc.type] || loc.type"', html)
                self.assertNotIn("'Winkel'", html)

    def test_aanhalingsteken_in_vertaling_breekt_de_uitdrukking_niet(self) -> None:
        with translation.override("fr"):
            catalogus = cast(Any, trans_real.translation("fr"))
            sleutel = "locatietype\x04Locatie"
            oud = catalogus._catalog[sleutel]
            catalogus._catalog[sleutel] = "L'endroit"
            try:
                html = render_to_string("webshop/includes/_location_tile.html")
            finally:
                catalogus._catalog[sleutel] = oud
        self.assertIn("other: 'L\\u0027endroit'", html)


class StukPrijsTalenTests(SimpleTestCase):
    def test_js_catalogus_vier_talen(self) -> None:
        for taal, verwacht in STUK.items():
            with self.subTest(taal=taal):
                catalogus = gettext.translation(
                    "djangojs", localedir=BASIS / "locale", languages=[taal]
                )
                self.assertEqual(catalogus.gettext("%(prijs)s/stuk"), verwacht)

    def test_onderbalk_plakt_geen_nl_achtervoegsel(self) -> None:
        html = (BASIS / "templates/webshop/checkout/_sticky_bar.html").read_text(encoding="utf-8")
        self.assertNotIn("'/stuk'", html)
        self.assertIn('x-text="stukPrijs(item)"', html)
        js = (BASIS / "static/js/webshop/checkout-drawer.js").read_text(encoding="utf-8")
        self.assertIn("gettext('%(prijs)s/stuk')", js)
