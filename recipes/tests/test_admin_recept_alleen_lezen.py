"""De recept-admin toont regels, koppels en rekenvelden alleen (COMMIT_R11c, ADR-0028).

Gram, %, stuksgewicht, batch en rekenwijze gaan via de vorm; een POST die ze toch meestuurt,
verandert niets.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.admin.sites import site
from django.contrib.auth.models import User

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.pas_toe.herstel import zet_rijen_als_vorm
from recipes.services.calc.schrijf import GewensteRegel, GewenstKoppel

D = Decimal


class ReceptAdminAlleenLezenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.beheerder = User.objects.create_superuser(
            username="r11c-admin", password="x"
        )  # noqa: S106
        self.client.force_login(self.beheerder)
        bloem = Ingredient.objects.create(tenant=self.tenant, name="R11c admin bloem")
        self.kind = Recipe.objects.create(tenant=self.tenant, name="R11c admin kind")
        zet_rijen_als_vorm(self.kind, [_regel(bloem, "100")], [])
        self.recept = Recipe.objects.create(
            tenant=self.tenant, name="R11c admin", final_weight=D("800")
        )
        koppel = GewenstKoppel(
            child_recipe_id=self.kind.pk, role="voorbereiding", percentage=D("20")
        )
        zet_rijen_als_vorm(self.recept, [_regel(bloem, "100")], [koppel])
        self.recept.refresh_from_db()

    def test_rekenvelden_en_inlines_zijn_alleen_lezen(self) -> None:
        model_admin: Any = site._registry[Recipe]
        for veld in ("final_weight", "batch_g", "rekenwijze", "batch_invoer", "default_quantity"):
            self.assertIn(veld, model_admin.readonly_fields)
        for inline in model_admin.inlines:
            if inline.model in (RecipeIngredient, RecipeComposition):
                self.assertIn("percentage", inline.readonly_fields)
                self.assertIn("amount_grams", inline.readonly_fields)
                self.assertFalse(inline(Recipe, site).has_add_permission(None))
                self.assertFalse(inline(Recipe, site).has_delete_permission(None))

    def test_wijzigpagina_toont_de_rekenvelden(self) -> None:
        response = self.client.get(f"/admin/recipes/recipe/{self.recept.pk}/change/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "R11c admin bloem")
        self.assertNotContains(response, 'name="final_weight"')
        self.assertNotContains(response, 'name="recipe_ingredients-0-percentage"')

    def test_post_met_rekenvelden_verandert_niets(self) -> None:
        voor = (
            list(RecipeIngredient.objects.filter(recipe=self.recept).values()),
            list(RecipeComposition.objects.filter(parent_recipe=self.recept).values()),
        )
        velden = Recipe.objects.filter(pk=self.recept.pk).values(
            "final_weight", "batch_g", "rekenwijze", "batch_invoer", "default_quantity"
        )[0]
        data = {
            "name": self.recept.name,
            "tenant": self.tenant.pk,
            "input_mode": self.recept.input_mode,
            "final_weight": "999",
            "batch_g": "1",
            "rekenwijze": "gram",
            "default_quantity": "7",
            "is_active": "on",
            "uitgang": self.recept.uitgang,
            "voorraad_eenheid": self.recept.voorraad_eenheid,
            "recipe_ingredients-TOTAL_FORMS": "1",
            "recipe_ingredients-INITIAL_FORMS": "1",
            "recipe_ingredients-0-id": str(self.recept.recipe_ingredients.get().pk),
            "recipe_ingredients-0-recipe": str(self.recept.pk),
            "recipe_ingredients-0-percentage": "55",
            "recipe_ingredients-0-amount_grams": "123",
            "components-TOTAL_FORMS": "0",
            "components-INITIAL_FORMS": "0",
            "preparation_steps-TOTAL_FORMS": "0",
            "preparation_steps-INITIAL_FORMS": "0",
        }
        response = self.client.post(f"/admin/recipes/recipe/{self.recept.pk}/change/", data)
        self.assertEqual(response.status_code, 302)  # opgeslagen, de rekenvelden genegeerd
        self.assertEqual(
            (
                list(RecipeIngredient.objects.filter(recipe=self.recept).values()),
                list(RecipeComposition.objects.filter(parent_recipe=self.recept).values()),
            ),
            voor,
        )
        self.assertEqual(Recipe.objects.filter(pk=self.recept.pk).values(*velden)[0], velden)


def _regel(ingredient: Ingredient, pct: str) -> GewensteRegel:
    return GewensteRegel(
        ingredient_id=ingredient.pk,
        percentage=D(pct),
        amount_grams=None,
        input_mode="pct",
        is_flour=True,
    )
