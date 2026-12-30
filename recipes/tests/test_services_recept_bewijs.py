"""Bewijspagina recepten en export (plan PLAN_RECEPT_AANNAMES_WEG, deel C, 6 dec 2026)."""

from __future__ import annotations

import json

from recipes.models import Recipe
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.tests.harnas.vormen import bouw_uit_gegevens
from recipes.tests.test_services_heen_en_terug import VORMEN, HeenEnTerugBasis


class ExportEnBewijsTests(HeenEnTerugBasis):
    def test_export_terug_te_laden_en_bewijs_groen(self) -> None:
        from recipes.services.heen_en_terug import exporteer
        from recipes.services.recept_bewijs import bewijs, bewijs_html

        data = json.loads(VORMEN.read_text(encoding="utf-8"))
        bouw_uit_gegevens(self.tenant, data)
        export = exporteer(self.tenant)
        self.assertLessEqual({r["naam"] for r in data}, {r["naam"] for r in export["recepten"]})
        for recept in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(recept)
        uitslag = bewijs(self.tenant, actor=self.user)
        ht = [r for r in uitslag["recepten"] if r["naam"].startswith("HT ")]
        self.assertEqual(len(ht), len(data))
        self.assertEqual([r["naam"] for r in ht if not r["groen"]], [])
        pagina = bewijs_html(uitslag)
        self.assertIn("rood</b> van", pagina)
        self.assertIn("HT watergeval 65 procent", pagina)
