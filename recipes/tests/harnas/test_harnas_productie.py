"""Harnas: wat productie per receptvorm afweegt ligt vast.

Trein A van "één rekenbron" belooft dat bestaande recepten op de gram gelijk blijven. Deze
test vergelijkt per vorm de grammen per ingrediënt (op de eigen batch en op 37 kg) met
`productie_verwacht.json`. Dat bestand is gemaakt met `HARNAS_SCHRIJF=1` en wordt alleen
bewust opnieuw gemaakt, met de reden in de commit (zie het runbook
`docs/runbooks/scherm-gelijk-aan-productie.md`).
"""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.tests.harnas.hulp import productie
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen

VERWACHT = Path(__file__).with_name("productie_verwacht.json")
GROTE_BATCH = Decimal("37000")


class HarnasProductieTests(MadeFlowTestCase):
    def _meet(self, *, vastleggen: bool = False) -> dict[str, Any]:
        recepten = {**bouw_vormen(self.tenant), **bouw_internet(self.tenant)}
        if vastleggen:
            for recept in Recipe.objects.filter(tenant=self.tenant):
                leg_rekenwijze_vast(recept)
            recepten = {naam: Recipe.objects.get(pk=r.pk) for naam, r in recepten.items()}
        return {
            naam: {"eigen": productie(recept), "37kg": productie(recept, GROTE_BATCH)}
            for naam, recept in recepten.items()
        }

    def test_productie_per_vorm_is_ongewijzigd(self) -> None:
        gemeten = self._meet()
        if os.environ.get("HARNAS_SCHRIJF") == "1":
            regels = ",\n".join(
                f"{json.dumps(naam, ensure_ascii=False)}: "
                f"{json.dumps(gemeten[naam], ensure_ascii=False, sort_keys=True)}"
                for naam in sorted(gemeten)
            )
            VERWACHT.write_text("{\n" + regels + "\n}\n")
        verwacht: dict[str, Any] = json.loads(VERWACHT.read_text())
        self.assertEqual(sorted(gemeten), sorted(verwacht))
        for naam in sorted(gemeten):
            with self.subTest(vorm=naam):
                self.assertEqual(gemeten[naam], verwacht[naam])

    def test_vastgelegde_rekenwijze_verandert_geen_gram(self) -> None:
        """De motor leest de rekenwijze (ADR-0027); voor elk recept blijft de uitkomst gelijk."""
        gemeten = self._meet(vastleggen=True)
        verwacht: dict[str, Any] = json.loads(VERWACHT.read_text())
        self.assertGreater(
            Recipe.objects.filter(tenant=self.tenant).exclude(rekenwijze="").count(), 60
        )
        for naam in sorted(gemeten):
            with self.subTest(vorm=naam):
                self.assertEqual(gemeten[naam], verwacht[naam])
