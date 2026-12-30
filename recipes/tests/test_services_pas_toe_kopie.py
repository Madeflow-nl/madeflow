"""Kopie via de vorm en het meelvinkje per regel (COMMIT_R13b). Verzonnen recepten."""

from __future__ import annotations

from decimal import Decimal as D

from core.models import Tenant
from recipes.constants import IngredientCategory, Rekenwijze
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.calc.pas_toe.lezen import vorm_van
from recipes.services.ingredient_crud import recepten_met_ingredient, update_ingredient
from recipes.services.recipe_duplicate import duplicate_recipe
from recipes.services.variant_maken import maak_variant
from recipes.tests.test_services_pas_toe_koppelen import _Deeg


def _zonder_sleutels(recept: Recipe) -> tuple[object, ...]:
    vorm = vorm_van(recept)
    return (
        vorm.rekenwijze,
        vorm.batch_g,
        vorm.stuk,
        vorm.aantal,
        tuple((r.ingredient_id, r.getal, r.is_flour, r.is_weekwater) for r in vorm.regels),
        tuple((k.kind_id, k.rol, k.rekenwijze, k.getal) for k in vorm.koppels),
    )


class KopieTests(_Deeg):
    def test_procentdeeg_met_weekwater_rekent_als_de_bron(self) -> None:
        RecipeIngredient.objects.filter(recipe=self.wit, ingredient=self.water).update(
            is_weekwater=True, amount_grams=D("812.5")
        )
        kopie = duplicate_recipe(self.wit, self.tenant)
        self.assertEqual(_zonder_sleutels(kopie), _zonder_sleutels(self.wit))
        self.assertEqual(self._gram_per_ingredient(kopie), self._gram_per_ingredient(self.wit))
        water = RecipeIngredient.objects.get(recipe=kopie, ingredient=self.water)
        self.assertTrue(water.is_weekwater)
        self.assertIsNone(water.amount_grams)  # procentregel zonder gram
        self.assertEqual(kopie.name, "Kopie van V-wit")

    def test_gramdeeg(self) -> None:
        vulling = Recipe.objects.create(
            tenant=self.tenant, name="V-vulling", rekenwijze=Rekenwijze.GRAM, batch_g=D("400")
        )
        RecipeIngredient.objects.create(
            recipe=vulling, ingredient=self.rozijn, amount_grams=D("400"), input_mode="gram"
        )
        kopie = duplicate_recipe(vulling, self.tenant)
        self.assertEqual(_zonder_sleutels(kopie), _zonder_sleutels(vulling))

    def test_variant_blijft_een_variant(self) -> None:
        variant = maak_variant(self.wit, self.tenant)
        kopie = duplicate_recipe(variant, self.tenant)
        self.assertEqual(_zonder_sleutels(kopie), _zonder_sleutels(variant))
        self.assertIsNotNone(vorm_van(kopie).basisdeeg)
        self.assertEqual(self._gram_per_ingredient(kopie), self._gram_per_ingredient(variant))

    def test_tweede_kopie_vrije_naam(self) -> None:
        duplicate_recipe(self.wit, self.tenant)
        self.assertEqual(duplicate_recipe(self.wit, self.tenant).name, "Kopie van V-wit (2)")


class MeelvinkjeTests(_Deeg):
    def test_Meelvinkje_categorie_naar_bloem_en_terug_laat_de_regels_staan(self) -> None:
        RecipeIngredient.objects.filter(recipe=self.krent, ingredient=self.rozijn).update(
            is_flour=False
        )
        update_ingredient(self.rozijn, self.tenant, category=IngredientCategory.BLOEM)
        self.assertFalse(
            RecipeIngredient.objects.get(recipe=self.krent, ingredient=self.rozijn).is_flour
        )
        update_ingredient(self.rozijn, self.tenant, category=IngredientCategory.OVERIG)
        self.assertTrue(
            RecipeIngredient.objects.get(recipe=self.wit, ingredient=self.bloem).is_flour
        )

    def test_recepten_met_ingredient_telt_alleen_de_eigen_bakkerij(self) -> None:
        self.assertEqual(recepten_met_ingredient(self.tenant, self.bloem), 3)  # brood, wit, krent
        self.assertEqual(recepten_met_ingredient(self.tenant, self.rozijn), 1)
        ander = Tenant.objects.create(name="Ander", slug="ander-r13b")
        vreemd = Ingredient.objects.create(tenant=ander, name="V-rozijn")
        self.assertEqual(recepten_met_ingredient(self.tenant, vreemd), 0)
