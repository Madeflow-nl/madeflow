"""Subrecept-regels via de ouder opslaan (V-kindregel, COMMIT_R6f; eerder: invoermodus per regel).

Sinds P1 bewaart een deeg met meel per regel alleen het percentage; de oude regel "gram blijft
gram" (receptversies, 26 nov 2026) gaat daarin op. Wat blijft: een ongewijzigd subrecept schrijft
niets (G8), en een getypte gram komt terug als gewicht van het subrecept.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import TwoTenantTestCase
from recipes.constants import Rekenwijze
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.pas_toe.productie import sla_kindregel_op


class KindInvoermodusTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="KI-bloem", category="meel")
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="KI-water", category="vocht"
        )
        self.kind = Recipe.objects.create(
            tenant=self.tenant,
            name="KI-desem",
            input_mode="pct",
            rekenwijze=Rekenwijze.PCT,
            batch_g=Decimal("1000"),
        )
        RecipeIngredient.objects.create(
            recipe=self.kind, ingredient=self.bloem, percentage=Decimal("100"), is_flour=True
        )
        RecipeIngredient.objects.create(
            recipe=self.kind, ingredient=self.water, percentage=Decimal("100"), display_order=1
        )
        self.ouder = Recipe.objects.create(tenant=self.tenant, name="KI-brood")
        RecipeComposition.objects.create(
            parent_recipe=self.ouder,
            child_recipe=self.kind,
            role="voorbereiding",
            amount_grams=Decimal("1000"),
        )

    def _regels(
        self, water: str, extra: list[dict[str, str]] | None = None
    ) -> list[dict[str, str]]:
        return [
            {"ingredient_id": str(self.bloem.pk), "percentage": "100.0000", "is_flour": "1"},
            {"ingredient_id": str(self.water.pk), "amount_grams": water, "input_mode": "gram"},
            *(extra or []),
        ]

    def test_ongewijzigd_schrijft_niets_g8(self) -> None:
        voor = self.kind.updated_at
        self.assertFalse(sla_kindregel_op(self.ouder, self.kind, self.tenant, self._regels("500")))
        self.kind.refresh_from_db()
        self.assertEqual(self.kind.updated_at, voor)

    def test_getypte_gram_wordt_percentage_en_komt_terug(self) -> None:
        extra = [{"ingredient_name": "KI-gist", "amount_grams": "5", "input_mode": "gram"}]
        self.assertTrue(
            sla_kindregel_op(self.ouder, self.kind, self.tenant, self._regels("520", extra))
        )
        self.kind.refresh_from_db()
        rijen = {
            r.ingredient.name: r for r in self.kind.recipe_ingredients.select_related("ingredient")
        }
        self.assertEqual(rijen["KI-water"].percentage, Decimal("104"))
        self.assertIsNone(rijen["KI-water"].amount_grams)
        self.assertEqual(rijen["KI-gist"].percentage, Decimal("1"))
        self.assertEqual({r.input_mode for r in rijen.values()}, {"pct"})
        # Meel blijft 500 g; 500 + 520 + 5.
        self.assertEqual(self.kind.batch_g, Decimal("1025.00"))
