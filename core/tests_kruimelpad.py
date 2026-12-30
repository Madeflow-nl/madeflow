"""Kruimelpad alleen op dieper liggende pagina's, altijd met › (PLAN_BACKOFFICE_OPRUIMEN COMMIT_11).

De productowner, 29 nov 2026: op hoofdpagina's zegt de zijbalk al waar je bent.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.urls import reverse

from core.test_base import MadeFlowTestCase, WinkelvoorraadAanMixin

HOOFDPAGINAS = (
    "orders:list",
    "products:list",
    "recipes:recipe_list",
    "recipes:ingredient_list",
    "production:matrix",
    "production:winkelvoorraad",
    "customers:list",
    "orders:invoice_list",
    "orders:reports",
    "sourcing:pakbon_wachtrij_page",
)


class KruimelpadTests(WinkelvoorraadAanMixin, MadeFlowTestCase):
    def test_geen_kruimelpad_op_hoofdpaginas(self) -> None:
        for url_name in HOOFDPAGINAS:
            with self.subTest(pagina=url_name):
                response = self.client.get(reverse(url_name))
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, 'class="breadcrumbs"')

    def test_overal_hetzelfde_scheidingsteken_en_geen_dashboard(self) -> None:
        templates = Path(settings.BASE_DIR) / "templates"
        for pad in templates.rglob("*.html"):
            tekst = pad.read_text()
            if "{% block breadcrumbs %}" not in tekst:
                continue
            start = tekst.index("{% block breadcrumbs %}")
            blok = tekst[start : tekst.index("{% endblock %}", start)]
            with self.subTest(template=str(pad.relative_to(templates))):
                self.assertNotIn("breadcrumb-sep", blok)
                self.assertNotIn(">/</span>", blok)
                self.assertNotIn("orders:dashboard", blok)
