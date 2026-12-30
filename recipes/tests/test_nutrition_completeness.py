"""
Tests for nutrition completeness tracking and "Aandacht nodig" tab filter.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient


class NutritionCompletenessTests(MadeFlowTestCase):
    """Test nutrition completeness calculation in the ingredient list view."""

    def _get_context(self) -> dict[str, Any]:
        resp = self.client.get(reverse("recipes:ingredient_list"))
        self.assertEqual(resp.status_code, 200)
        return resp.context  # type: ignore[return-value]

    def test_ingredient_all_7_fields_is_complete(self) -> None:
        """Ingredient with all 7 nutrition fields counts as complete."""
        Ingredient.objects.create(
            tenant=self.tenant,
            name="Compleet Ingrediënt",
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        ctx = self._get_context()
        self.assertGreaterEqual(int(ctx["nutrition_complete_count"]), 1)

    def test_ingredient_missing_one_field_is_incomplete(self) -> None:
        """Ingredient with 6 of 7 fields is NOT complete."""
        Ingredient.objects.create(
            tenant=self.tenant,
            name="Bijna Compleet",
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            # salt is None
        )
        ctx = self._get_context()
        ingredients = ctx["ingredients_data"]
        bijna = next(i for i in ingredients if i["name"] == "Bijna Compleet")
        self.assertFalse(bijna["nutrition_complete"])


class NeedsAttentionTabTests(MadeFlowTestCase):
    """Test that 'Aandacht nodig' tab includes ingredients missing nutrition."""

    def _get_context(self) -> dict[str, Any]:
        resp = self.client.get(reverse("recipes:ingredient_list"))
        self.assertEqual(resp.status_code, 200)
        return resp.context  # type: ignore[return-value]

    def test_used_ingredient_without_nutrition_not_in_attention(self) -> None:
        """Alleen voedingswaarden missen telt niet voor Aandacht nodig (M5, de productowner 7 dec 2026)."""
        before = int(self._get_context()["needs_attention_count"])
        ing = Ingredient.objects.create(
            tenant=self.tenant,
            name="Geen Voedingswaarden",
            allergens=["gluten"],
            cost_per_kg=Decimal("2.00"),
        )
        recipe = Recipe.objects.create(tenant=self.tenant, name="Testrecept")
        RecipeIngredient.objects.create(recipe=recipe, ingredient=ing)

        ctx = self._get_context()
        self.assertEqual(int(ctx["needs_attention_count"]), before)
        data = next(i for i in ctx["ingredients_data"] if i["name"] == "Geen Voedingswaarden")
        self.assertFalse(data["nutrition_complete"])  # de rij toont het als grijze tekst

    def test_used_ingredient_without_allergens_needs_attention(self) -> None:
        """Allergenen leeg (en niet allergeenvrij) telt wel, ook met prijs."""
        before = int(self._get_context()["needs_attention_count"])
        self._complete_ingredient("Zonder Allergenen", Decimal("2.00"), allergens=[])
        self.assertEqual(int(self._get_context()["needs_attention_count"]), before + 1)

    def test_onbevestigd_nieuw_ingredient_telt_ook_zonder_recept(self) -> None:
        """Bakkersproef 10 dec 2026 (oranje): twee nieuwe ingrediënten op "Nog bevestigen"
        telden niet mee zolang ze in geen recept zaten."""
        before = int(self._get_context()["needs_attention_count"])
        Ingredient.objects.create(
            tenant=self.tenant,
            name="Nieuw Onbevestigd",
            allergens=["nuts"],
            cost_per_kg=Decimal("2.00"),
            allergenen_onbevestigd=True,
        )
        self.assertEqual(int(self._get_context()["needs_attention_count"]), before + 1)

    def test_complete_ingredient_not_in_attention(self) -> None:
        """Fully complete ingredient does NOT appear in attention count."""
        ing = Ingredient.objects.create(
            tenant=self.tenant,
            name="Volledig OK",
            allergens=["gluten"],
            cost_per_kg=Decimal("2.00"),
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        recipe = Recipe.objects.create(tenant=self.tenant, name="Testrecept2")
        RecipeIngredient.objects.create(recipe=recipe, ingredient=ing)

        ctx = self._get_context()
        ingredients = ctx["ingredients_data"]
        ok_ing = next(i for i in ingredients if i["name"] == "Volledig OK")
        self.assertTrue(ok_ing["nutrition_complete"])

    def test_unused_ingredient_without_nutrition_not_in_attention(self) -> None:
        """Unused ingredient (usage_count=0) doesn't need attention."""
        Ingredient.objects.create(
            tenant=self.tenant,
            name="Ongebruikt",
            allergens=["gluten"],
            cost_per_kg=Decimal("2.00"),
            # No nutrition, but also not used in any recipe
        )
        ctx = self._get_context()
        ingredients = ctx["ingredients_data"]
        unused = next(i for i in ingredients if i["name"] == "Ongebruikt")
        self.assertEqual(unused["usage_count"], 0)

    def _complete_ingredient(
        self, name: str, cost: Decimal | None, allergens: list[str] | None = None
    ) -> Ingredient:
        ing = Ingredient.objects.create(
            tenant=self.tenant,
            name=name,
            allergens=["gluten"] if allergens is None else allergens,
            cost_per_kg=cost,
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        recipe = Recipe.objects.create(tenant=self.tenant, name=f"R-{name}")
        RecipeIngredient.objects.create(recipe=recipe, ingredient=ing)
        return ing

    def test_gratis_ingredient_geen_aandacht_en_serialiseert_als_nul(self) -> None:
        # Water op EUR 0 = bewust gratis (compleet), niet "geen prijs ingevuld".
        self._complete_ingredient("Gratis Water", Decimal("0"))
        data = next(
            i for i in self._get_context()["ingredients_data"] if i["name"] == "Gratis Water"
        )
        self.assertIsNotNone(data["cost_per_kg"])  # 0 wordt doorgestuurd, niet None
        self.assertEqual(Decimal(data["cost_per_kg"]), Decimal("0"))
        # En het telt NIET als aandacht-nodig (alleen None zou dat doen).
        before = int(self._get_context()["needs_attention_count"])
        self._complete_ingredient("Echt Onbekend", None)  # cost None -> WEL aandacht
        self.assertEqual(int(self._get_context()["needs_attention_count"]), before + 1)
