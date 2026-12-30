"""
Basisdeeg-wrapper met een eigen PERCENTAGE-ingrediënt (Bloembrood, 25 nov 2026).

Bloembrood = Zondagsbrood (basisdeeg, rest-gewicht) + 6,69% bloemen/kruiden. De engine
leende de basisdeeg-bloem alleen als de wrapper geen eigen ingrediënten had; met dat ene
%-ingrediënt werd 6,69% het hele percentage en kreeg Bloembrood 920 g bloemen en geen
deeg. Een eigen GRAM-ingrediënt blijft buiten het lenen (dat valt in pct-modus weg, zie
PLAN_WRAPPER_EXTRA_PERCENTAGE T3); dat gedrag verandert niet.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recipe_calc import calculate


class WrapperEigenPercentageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="BB-bloem", category="meel")
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="BB-water", category="vocht"
        )
        self.kruiden = Ingredient.objects.create(tenant=self.tenant, name="BB-kruiden")
        self.rozijn = Ingredient.objects.create(tenant=self.tenant, name="BB-rozijn")
        self.basis = Recipe.objects.create(tenant=self.tenant, name="BB-basis", input_mode="pct")
        RecipeIngredient.objects.create(
            recipe=self.basis, ingredient=self.bloem, percentage=Decimal("100"), is_flour=True
        )
        RecipeIngredient.objects.create(
            recipe=self.basis, ingredient=self.water, percentage=Decimal("53")
        )
        self.wrapper = Recipe.objects.create(
            tenant=self.tenant, name="BB-bloembrood", input_mode="pct"
        )
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper, child_recipe=self.basis, role="basisdeeg"
        )

    def _grammen(self) -> dict[str, Decimal]:
        result = calculate(recipe=self.wrapper, quantity=1, stuksgewicht=Decimal("800"))
        return {
            ing.ingredient_name: ing.grams for comp in result.components for ing in comp.ingredients
        } | {"totaal": result.total_dough_weight}

    def test_eigen_percentage_rekent_over_de_basisdeeg_bloem(self) -> None:
        RecipeIngredient.objects.create(
            recipe=self.wrapper, ingredient=self.kruiden, percentage=Decimal("6.69")
        )

        g = self._grammen()

        # bloem x (1 + 0,53 + 0,0669) = 800 -> bloem 500,97; kruiden 6,69% daarvan.
        self.assertEqual(g["totaal"], Decimal("800.00"))
        self.assertAlmostEqual(g["BB-bloem"], Decimal("500.97"), delta=Decimal("0.02"))
        self.assertAlmostEqual(g["BB-kruiden"], Decimal("33.51"), delta=Decimal("0.02"))

    def test_eigen_gram_ingredient_houdt_het_bestaande_gedrag(self) -> None:
        """Gram-only eigen regel: geen lenen (T3 uit PLAN_WRAPPER_EXTRA_PERCENTAGE)."""
        RecipeIngredient.objects.create(
            recipe=self.wrapper, ingredient=self.rozijn, amount_grams=Decimal("100")
        )

        g = self._grammen()

        self.assertEqual(g["BB-rozijn"], Decimal("100.00"))
        self.assertEqual(g["totaal"], Decimal("800.00"))
