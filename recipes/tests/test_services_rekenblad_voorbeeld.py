"""Het rekenblad-voorbeeld: wat het scherm tijdens wijzigen toont is wat opslaan bewaart."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any

from core.models import ActivityLog
from core.services.activity_log import geen_audit, log_activity
from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.services.recipe_update import update_recipe_production
from recipes.services.rekenblad import rekenblad
from recipes.services.rekenblad_voorbeeld import voorbeeld
from recipes.tests.harnas.hulp import staat
from recipes.tests.harnas.vormen import bouw_vormen
from recipes.tests.test_services_opslag_ongewijzigd import invoer

D = Decimal


def _gram(blad: dict[str, Any]) -> dict[str, float]:
    return {
        f"{sleutel}/{r['naam']}/{i}": r["gram"]
        for sleutel, regels in blad["regels"].items()
        for i, r in enumerate(regels)
    }


class RekenbladVoorbeeldTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)
        for recept in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(recept)

    def _structuur(self, recept: Recipe, water: dict[str, Any]) -> dict[str, Any]:
        regels, koppels = invoer(recept)
        regels = [replace(r, **water) if r.ingredient_name == "Water" else r for r in regels]
        return {
            "name": recept.name,
            "ingredient_inputs": regels,
            "component_inputs": koppels or None,
            "input_mode": recept.input_mode,
            "loaded_updated_at": recept.updated_at,
            "weiger_zonder_hoeveelheid": True,
        }

    def test_voorbeeld_is_wat_opslaan_bewaart(self) -> None:
        for naam, water in (
            ("01_pct", {"percentage": D("72")}),
            ("03_gram_zonder_pct", {"amount_grams": D("4000")}),
            ("10_voordeeg_pct_hoofd", {"percentage": D("70")}),
            ("16_genest", {"percentage": D("68")}),
        ):
            with self.subTest(vorm=naam):
                recept = Recipe.objects.get(pk=self.vormen[naam].pk)
                structuur = self._structuur(recept, water)
                voor = staat(recept)
                opgeslagen = rekenblad(recept)
                blad = voorbeeld(recept, self.tenant, structuur, None)
                self.assertNotEqual(_gram(blad), _gram(opgeslagen))  # de wijziging telt mee
                # Niets opgeslagen.
                self.assertEqual(staat(Recipe.objects.get(pk=recept.pk)), voor)
                # Dan echt opslaan: het rekenblad is gelijk aan het voorbeeld.
                recept = Recipe.objects.get(pk=recept.pk)
                update_recipe_structure(recipe=recept, tenant=self.tenant, **structuur)
                na = rekenblad(Recipe.objects.get(pk=recept.pk))
                self.assertEqual(_gram(blad), _gram(na))

    def test_productie_wijziging(self) -> None:
        recept = Recipe.objects.get(pk=self.vormen["01_pct"].pk)
        voor = rekenblad(recept)
        blad = voorbeeld(
            recept, self.tenant, None, {"default_quantity": (recept.default_quantity or 1) * 2}
        )
        self.assertAlmostEqual(blad["batch"], voor["batch"] * 2, delta=0.1)
        self.assertEqual(Recipe.objects.get(pk=recept.pk).default_quantity, recept.default_quantity)
        update_recipe_production(
            recipe=Recipe.objects.get(pk=recept.pk),
            default_quantity=(recept.default_quantity or 1) * 2,
        )
        self.assertEqual(_gram(blad), _gram(rekenblad(Recipe.objects.get(pk=recept.pk))))

    def test_geen_audit_en_geen_logregel(self) -> None:
        recept = Recipe.objects.get(pk=self.vormen["01_pct"].pk)
        aantal = ActivityLog.objects.count()
        with self.assertNoLogs("core.services.activity_log", level="INFO"):
            voorbeeld(recept, self.tenant, self._structuur(recept, {"percentage": D("72")}), None)
        self.assertEqual(ActivityLog.objects.count(), aantal)

    def test_geen_audit_is_tijdelijk(self) -> None:
        with geen_audit():
            log_activity(tenant=self.tenant, actor=None, action="x", target_type="recipe")
        log_activity(tenant=self.tenant, actor=None, action="y", target_type="recipe")
        self.assertEqual(
            list(
                ActivityLog.objects.filter(action__in=["x", "y"]).values_list("action", flat=True)
            ),
            ["y"],
        )
