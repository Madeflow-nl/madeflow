"""Eigen producttegel voor de kassa (PLAN_KASSA_ZOALS_DE_DEMO, COMMIT_01).

De kassa laadt de gedeelde productkiezer met kassa_tegel=True en krijgt dan
templates/kassa/_tegel.html (sinds COMMIT_05 in de vorm van de demo). De
backoffice-kiezer zelf mag door de kassastijl niet veranderen.
"""

import re
from pathlib import Path

from django.conf import settings
from django.template import Context, Template
from django.test import SimpleTestCase

_TEMPLATES = Path(__file__).resolve().parent.parent / "templates"


def _render(kassa_tegel: bool) -> str:
    bron = '{% include "orders/_product_picker.html" with kassa_tegel=k %}'
    return Template(bron).render(Context({"k": kassa_tegel}))


def _tegel(html: str) -> str:
    """Het stuk tussen de productlus en het uitklapvak, zonder witruimte en commentaar."""
    # Kassa: de platte lijst van C10b (kgTegels); backoffice: de gewone lijst.
    plat = html.find('<template x-for="p in kgTegels"')
    begin = plat if plat != -1 else html.index('<template x-for="p in filteredProducts"')
    eind = html.index('class="pos-tile-expanded"', begin)
    return re.sub(r"\s+", " ", html[begin:eind]).strip()


class KassaTegelPartialTests(SimpleTestCase):
    def test_kassa_krijgt_eigen_tegel_backoffice_niet(self) -> None:
        kassa, backoffice = _tegel(_render(True)), _tegel(_render(False))
        self.assertIn("k-ptegel", kassa)
        # Sinds het openen-werk (PLAN_KASSA_HANDHELD): één effect vult de tegel, ook het label.
        self.assertIn('x-effect="kassaTegelVul($el, p, $data)"', kassa)
        self.assertNotIn("k-ptegel", backoffice)
        self.assertNotIn("kassaTegelVul", backoffice)
        js = (Path(settings.BASE_DIR) / "static/js/kassa/kassa_tegels.js").read_text()
        self.assertIn("window.kassaTegelLabel(p)", js)

    def test_kassategel_houdt_de_foto(self) -> None:
        kassa = _tegel(_render(True))
        self.assertIn('class="pos-tile-img"', kassa)
        js = (Path(settings.BASE_DIR) / "static/js/kassa/kassa_tegels.js").read_text()
        self.assertIn("d.img.setAttribute('src', p.image_url)", js)

    def test_backoffice_kiezer_laadt_de_kassategel_niet(self) -> None:
        # De keuze kassa/backoffice staat sinds C10b in de tegel-include van de kiezer.
        bron = (_TEMPLATES / "orders/_picker_tegel_item.html").read_text()
        self.assertIn("{% if kassa_tegel %}", bron)
        self.assertIn(
            "orders/_picker_tegel_item.html",
            (_TEMPLATES / "orders/_product_picker.html").read_text(),
        )
        for scherm in ("order_create.html", "detail/_modal_product_selection.html"):
            tekst = (_TEMPLATES / "orders" / scherm).read_text()
            self.assertNotIn("kassa_tegel", tekst, scherm)

    def test_kassaschermen_laden_de_kassategel(self) -> None:
        for scherm in ("verkoop.html", "bestelling.html", "afhalen.html"):
            tekst = (_TEMPLATES / "kassa" / scherm).read_text()
            self.assertIn('"orders/_product_picker.html" with kassa_tegel=True', tekst, scherm)
