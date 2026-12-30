"""De structuuropslag via ``pas_toe`` (COMMIT_R6e): ``sla_structuur_op`` en de oude schrijfweg.

Scherm = opgeslagen: na opslaan toont het rekenblad wat de regeltabel bewaarde (de brug in
``rekenblad.bereken_opgeslagen`` tot R5). De K-gevallen door het echte werkvel staan in de
proefset (``harnas/test_proefset_typen.py``); hier de regels van de opslag zelf.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.models_versie import RecipeVersion
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.services.rekenblad import rekenblad
from recipes.services.structuur_oude_weg import schrijf_oude_weg
from recipes.tests.harnas.hulp import staat
from recipes.tests.harnas.vormen import bouw_vormen
from recipes.tests.test_services_opslag_ongewijzigd import invoer

D = Decimal


class OpslaanViaPasToeTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)
        for recept in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(recept)

    def _vorm(self, naam: str) -> Recipe:
        recept = self.vormen[naam]
        recept.refresh_from_db()
        return recept

    def _sla_op(
        self,
        recept: Recipe,
        regels: list[IngredientInput],
        koppels: list[ComponentInput],
        **extra: Any,
    ) -> Recipe:
        update_recipe_structure(
            recipe=recept,
            tenant=self.tenant,
            name=recept.name,
            ingredient_inputs=regels,
            component_inputs=koppels,
            input_mode=recept.input_mode,
            loaded_updated_at=Recipe.objects.get(pk=recept.pk).updated_at,
            **extra,
        )
        return Recipe.objects.get(pk=recept.pk)

    def _gram(self, recept: Recipe, naam: str) -> float:
        blad = rekenblad(recept)
        return next(
            float(r["gram"])
            for rs in blad["regels"].values()
            for r in rs
            if r["naam"] == naam and r.get("recipe_id", recept.pk) == recept.pk
        )

    def test_g4_procent_wijzigen_houdt_de_batch_en_bewaart_geen_gram(self) -> None:
        recept = self._vorm("02_gram_met_pct")
        voor = rekenblad(recept)["batch"]
        regels, koppels = invoer(recept)
        regels[1] = replace(regels[1], percentage=D("70"), input_mode="pct")
        na = self._sla_op(recept, regels, koppels)
        self.assertAlmostEqual(rekenblad(na)["batch"], voor, delta=0.01)
        water = RecipeIngredient.objects.get(recipe=na, display_order=1)
        self.assertEqual((water.percentage, water.amount_grams), (D("70"), None))
        # P1: na een echte wijziging heeft geen regel van het procentdeeg nog een gram.
        self.assertFalse(
            RecipeIngredient.objects.filter(recipe=na, amount_grams__isnull=False).exists()
        )

    def test_g3_getypte_gram_komt_exact_terug(self) -> None:
        recept = self._vorm("01_pct")
        regels, koppels = invoer(recept)
        regels[1] = replace(regels[1], amount_grams=D("4754"), input_mode="gram")
        na = self._sla_op(recept, regels, koppels)
        self.assertAlmostEqual(self._gram(na, "Water"), 4754, delta=0.01)
        self.assertEqual(na.rekenwijze, "pct")

    def test_g8_ongewijzigd_opslaan_schrijft_niets_en_laat_oude_grammen_staan(self) -> None:
        recept = self._vorm("02_gram_met_pct")
        voor, versies = staat(recept), RecipeVersion.objects.filter(recipe=recept).count()
        na = self._sla_op(recept, *invoer(recept))
        self.assertEqual(staat(na), voor)
        self.assertEqual(RecipeVersion.objects.filter(recipe=recept).count(), versies)

    def test_v_gram_batch_is_de_som(self) -> None:
        recept = self._vorm("03_gram_zonder_pct")
        regels, koppels = invoer(recept)
        regels[0] = replace(regels[0], amount_grams=D("600"))
        na = self._sla_op(recept, regels, koppels)
        som = sum(
            (
                g or D(0)
                for g in RecipeIngredient.objects.filter(recipe=na).values_list(
                    "amount_grams", flat=True
                )
            ),
            D(0),
        )
        self.assertEqual(na.batch_g, som)

    def test_v_rest0_weigert_en_bewaart_niets(self) -> None:
        recept = self._vorm("01_pct")
        voor = staat(recept)
        regels, koppels = invoer(recept)
        regels[1] = replace(regels[1], percentage=D("-5"), input_mode="pct")
        with self.assertRaises(ValidationError):
            self._sla_op(recept, regels, koppels)
        self.assertEqual(staat(Recipe.objects.get(pk=recept.pk)), voor)

    def test_subrecept_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        recept = self._vorm("01_pct")
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd voordeeg")
        voor = staat(recept)
        regels, _ = invoer(recept)
        with self.assertRaises((ValidationError, Recipe.DoesNotExist)):
            self._sla_op(
                recept,
                regels,
                [ComponentInput(child_recipe_id=vreemd.pk, amount_grams=D("100"))],
            )
        self.assertEqual(staat(Recipe.objects.get(pk=recept.pk)), voor)

    def test_stale_write_wordt_geweigerd(self) -> None:
        recept = self._vorm("01_pct")
        oud = recept.updated_at
        Recipe.objects.filter(pk=recept.pk).update(name="Intussen anders")
        recept.refresh_from_db()
        with self.assertRaises(ValidationError):
            update_recipe_structure(
                recipe=recept,
                tenant=self.tenant,
                name="x",
                ingredient_inputs=invoer(recept)[0],
                component_inputs=[],
                loaded_updated_at=oud.replace(year=oud.year - 1),
            )

    def test_bestaande_lege_koppeling_blijft_leeg(self) -> None:
        recept = self._vorm("13_koppel_leeg_los")
        regels, koppels = invoer(recept)
        regels[1] = replace(regels[1], percentage=D("66"), input_mode="pct")
        na = self._sla_op(recept, regels, koppels)
        koppel = RecipeComposition.objects.get(parent_recipe=na)
        self.assertEqual((koppel.percentage, koppel.amount_grams), (None, None))


class VariantMakenTests(TwoTenantTestCase):
    """Een kopie die een basisdeeg krijgt: het hele deeg blijft, de extra komt erbij."""

    def test_nieuw_basisdeeg_maakt_een_variant_met_hetzelfde_deeg(self) -> None:
        bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        Ingredient.objects.create(tenant=self.tenant, name="Walnoot", category="overig")
        verlies = {"production_loss": D("15"), "bake_loss": D("0")}
        basis = Recipe.objects.create(
            tenant=self.tenant, name="Wit", final_weight=D("800"), **verlies
        )
        kopie = Recipe.objects.create(
            tenant=self.tenant, name="Wit met noten", final_weight=D("800"), **verlies
        )
        for recept in (basis, kopie):
            RecipeIngredient.objects.create(
                recipe=recept, ingredient=bloem, percentage=D("100"), is_flour=True
            )
            RecipeIngredient.objects.create(
                recipe=recept, ingredient=water, percentage=D("60"), display_order=1
            )
            leg_rekenwijze_vast(recept)
        update_recipe_structure(
            recipe=kopie,
            tenant=self.tenant,
            name=kopie.name,
            ingredient_inputs=[IngredientInput("Walnoot", D("20"), None, "pct", False)],
            component_inputs=[ComponentInput(child_recipe_id=basis.pk, role="basisdeeg")],
            loaded_updated_at=kopie.updated_at,
        )
        kopie.refresh_from_db()
        rest = RecipeComposition.objects.get(parent_recipe=kopie)
        self.assertEqual(rest.rekenwijze, "rest")
        # Deeg 800 / 0,85 = 941,18 g (588,24 g meel) blijft; 20 % noten = 117,65 g erbij.
        self.assertEqual(kopie.batch_g, D("1058.83"))
        # 1058,83 x 0,85 = 900,0055 -> 900,01 (afronding van de batch op 0,01 g).
        self.assertEqual(kopie.final_weight, D("900.01"))


class OudeSchrijfwegTests(TwoTenantTestCase):
    """Een deeg dat niet eenduidig is (procentkoppel zonder eigen meel) bewaart zoals voorheen."""

    def test_niet_eenduidig_deeg_gaat_de_oude_weg(self) -> None:
        vormen = bouw_vormen(self.tenant)
        recept = vormen["23_eigen_plus_pctkoppel"]
        recept.refresh_from_db()
        self.assertEqual(recept.rekenwijze, "")
        regels, koppels = invoer(recept)
        regels[0] = replace(regels[0], amount_grams=D("40"))
        update_recipe_structure(
            recipe=recept,
            tenant=self.tenant,
            name=recept.name,
            ingredient_inputs=regels,
            component_inputs=koppels,
            input_mode=recept.input_mode,
            loaded_updated_at=recept.updated_at,
        )
        zaden = RecipeIngredient.objects.get(recipe=recept, display_order=0)
        self.assertEqual(zaden.amount_grams, D("40.00"))

    def test_oude_weg_schrijft_regels_en_koppels(self) -> None:
        vormen = bouw_vormen(self.tenant)
        recept = vormen["03_gram_zonder_pct"]
        regels, koppels = invoer(recept)
        regels[0] = replace(regels[0], amount_grams=D("123"))
        schrijf_oude_weg(recept, self.tenant, regels, koppels, set(), {})
        regel = RecipeIngredient.objects.get(recipe=recept, display_order=0)
        self.assertEqual(regel.amount_grams, D("123.00"))
