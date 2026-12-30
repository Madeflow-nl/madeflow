"""Klikproef 9 dec (laag): "Gebruikt in 1 producten" en "1 recepten" in de zijbalk en op de kaartkop.

Zoals ``_qv_ingredient.html``: een vertaalde zin voor één en een voor meer, het scherm kiest.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

_DETAIL = Path(settings.BASE_DIR) / "templates" / "recipes" / "detail"


class GebruiktInMeervoudTests(SimpleTestCase):
    def test_zijbalk_kiest_enkelvoud_bij_een(self) -> None:
        bron = (_DETAIL / "_side_gebruikt_in.html").read_text(encoding="utf-8")
        self.assertIn('{% translate "1 product" as t_product_een %}', bron)
        self.assertIn("{{ aantal }} recept{% endblocktranslate %}", bron)
        self.assertIn("sideUsedIn().products.length === 1", bron)
        self.assertIn("sideUsedIn().recipes.length === 1", bron)

    def test_kaartkop_kiest_enkelvoud_bij_een(self) -> None:
        bron = (_DETAIL / "_structuur.html").read_text(encoding="utf-8")
        self.assertIn("gebruikt in {{ aantal }} recept{% endblocktranslate %}", bron)
        self.assertIn("section.used_in_count === 1", bron)
