"""Een leeg, ongebruikt recept echt verwijderen (los subrecept uit de kiezer, 26 nov 2026)."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recept_leeg_verwijderen import is_leeg_en_ongebruikt, verwijder_leeg_recept


class LeegReceptVerwijderenTests(TwoTenantTestCase):
    def test_leeg_recept_gaat_weg_met_een_logregel(self) -> None:
        los = Recipe.objects.create(tenant=self.tenant, name="Tikfout")
        self.assertTrue(is_leeg_en_ongebruikt(los))

        verwijder_leeg_recept(los, actor=self.user)

        self.assertFalse(Recipe.objects.filter(pk=los.pk).exists())
        self.assertTrue(
            ActivityLog.objects.filter(action="recipe_deleted_empty", target_id=los.pk).exists()
        )

    def test_recept_met_inhoud_of_gebruik_blijft(self) -> None:
        gevuld = Recipe.objects.create(tenant=self.tenant, name="Gevuld")
        bloem = Ingredient.objects.create(tenant=self.tenant, name="L-bloem", category="meel")
        RecipeIngredient.objects.create(recipe=gevuld, ingredient=bloem, amount_grams=Decimal("5"))
        gebruikt = Recipe.objects.create(tenant=self.tenant, name="Gebruikt")
        ouder = Recipe.objects.create(tenant=self.tenant, name="Ouder")
        RecipeComposition.objects.create(parent_recipe=ouder, child_recipe=gebruikt)

        for recept in (gevuld, gebruikt):
            with self.assertRaises(ValidationError):
                verwijder_leeg_recept(recept)
            self.assertTrue(Recipe.objects.filter(pk=recept.pk).exists())

    def test_api_verwijdert_alleen_eigen_lege_recepten(self) -> None:
        los = Recipe.objects.create(tenant=self.tenant, name="Los")
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd")

        url = reverse("recipes:api_recipe_verwijder_leeg", args=[vreemd.pk])
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertTrue(Recipe.objects.filter(pk=vreemd.pk).exists())

        url = reverse("recipes:api_recipe_verwijder_leeg", args=[los.pk])
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertFalse(Recipe.objects.filter(pk=los.pk).exists())

    def test_recept_dat_alleen_in_een_versie_van_een_ander_recept_staat_blijft(self) -> None:
        from recipes.models_versie import RecipeVersion

        los = Recipe.objects.create(tenant=self.tenant, name="In proef")
        ander = Recipe.objects.create(tenant=self.tenant, name="Ander")
        RecipeVersion.objects.create(
            tenant=self.tenant,
            recipe=ander,
            nummer=1,
            status="proef",
            snapshot={"koppelingen": [{"child_recipe_id": los.pk}]},
        )

        self.assertFalse(is_leeg_en_ongebruikt(los))
        with self.assertRaises(ValidationError):
            verwijder_leeg_recept(los)
