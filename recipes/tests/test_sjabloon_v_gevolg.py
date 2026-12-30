"""R16i deel 1a (R12b V-gevolg): de regel "Dit deeg zit in n recepten" boven de opslagknop.

De tekst zelf komt uit ``gevolg.js`` (``deegZitIn``, JS-unit ``recipe-gevolg.spec.js``) met
``used_in.recipes`` van het detail-antwoord (alleen de eigen bakkerij, zie
``test_services_recipe_detail_context.py``); hier alleen dat het sjabloon hem toont.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

_KOP = Path(settings.BASE_DIR) / "templates" / "recipes" / "detail" / "_page_header.html"
_DETAIL = Path(settings.BASE_DIR) / "templates" / "recipes" / "detail.html"


class VGevolgSjabloonTests(SimpleTestCase):
    def test_regel_staat_in_de_kop_voor_de_knoppen(self) -> None:
        bron = _KOP.read_text(encoding="utf-8")
        regel = bron.index('x-text="vGevolgTekst()"')
        self.assertIn('class="rd-check"', bron[regel - 200 : regel])
        self.assertLess(regel, bron.index('@click="saveAll()"'))

    def test_band_zwijgt_als_de_regel_er_staat(self) -> None:
        # Fixronde klikproef 9 dec, punt 7: bij wijzigen zegt de regel boven de opslagknop het; de
        # band bovenin toont dan alleen de knop terug (de tekst komt uit desemBandTekst, JS-unit).
        bron = _DETAIL.read_text(encoding="utf-8")
        band = bron.index('class="rd-productmelding"')
        self.assertIn('x-show="desemBandTekst() || terugRecept()"', bron[band : band + 120])
        tekst = bron.index('x-text="desemBandTekst()"')
        self.assertIn('x-show="desemBandTekst()"', bron[tekst - 120 : tekst])
