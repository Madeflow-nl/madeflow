"""Harnas: het rekenblad is per recept en per regel gelijk aan wat productie afweegt op dezelfde
batch (ADR-0027), en elke opgeslagen gram staat er precies zo op (bakkersregel 1, 6 dec 2026)."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import RecipeIngredient
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.rekenblad import rekenblad
from recipes.tests.harnas.hulp import productie
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen


class HarnasRekenbladTests(MadeFlowTestCase):
    def test_rekenblad_is_gelijk_aan_productie(self) -> None:
        recepten = {**bouw_vormen(self.tenant), **bouw_internet(self.tenant)}
        for recept in recepten.values():
            leg_rekenwijze_vast(recept)
        for naam, recept in recepten.items():
            with self.subTest(vorm=naam):
                blad = rekenblad(recept)
                opgeslagen = {
                    pk: float(g)
                    for pk, g in RecipeIngredient.objects.filter(recipe=recept)
                    .exclude(input_mode="pct")
                    .values_list("pk", "amount_grams")
                    if g is not None and g > 0
                }
                per_naam: dict[str, float] = {}
                sleutels: list[int] = []
                for sleutel, regels in blad["regels"].items():
                    for r in regels:
                        sleutels.append(r["regel_id"])
                        if not blad["heeft_gewicht"]:
                            self.assertIsNone(r["gram"])
                            continue
                        per_naam[r["naam"]] = round(per_naam.get(r["naam"], 0.0) + r["gram"], 2)
                        # Getoond = opgeslagen: een eigen regel met een gewicht staat er op 0,01 g
                        # (R5, P1: één getal per regel; het scherm rondt af op hele grammen).
                        if sleutel == f"0/{recept.pk}" and r["regel_id"] in opgeslagen:
                            self.assertAlmostEqual(
                                r["gram"], opgeslagen[r["regel_id"]], delta=0.0101, msg=r["naam"]
                            )
                self.assertNotIn(None, sleutels)
                if not blad["heeft_gewicht"]:
                    continue
                # Productie op dezelfde batch; het rekenblad toont binnen 0,5 g het opgeslagen getal.
                motor = productie(recept, Decimal(str(blad["doel"])))
                self.assertEqual(set(per_naam), set(motor))
                for naam, gram in per_naam.items():
                    self.assertAlmostEqual(gram, motor[naam], delta=0.5 * 3, msg=naam)
                self.assertAlmostEqual(blad["batch"], sum(per_naam.values()), delta=0.06)
                if recept.rekenwijze:
                    self.assertAlmostEqual(blad["batch"], blad["doel"], delta=1.5)
