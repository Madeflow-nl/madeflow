"""Tests voor de herkomst van een wijziging in de ingredient-changelog."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, IngredientChangeLog
from recipes.services.ingredient_crud import update_ingredient


class IngredientHerkomstTests(MadeFlowTestCase):
    def test_herkomst_staat_in_de_changelog_ook_bij_gelijke_prijs(self) -> None:
        ingredient = Ingredient.objects.create(tenant=self.tenant, name="Testbloem")
        for datum in ("2026-05-01", "2026-05-02"):
            update_ingredient(
                ingredient, self.tenant, cost_per_kg=Decimal("1.20"), herkomst={"datum": datum}
            )

        logs = list(IngredientChangeLog.objects.order_by("pk"))
        self.assertEqual([log.changes["herkomst"]["datum"] for log in logs][-1], "2026-05-02")
        self.assertIn("cost_per_kg", logs[0].changes)
        self.assertNotIn("cost_per_kg", logs[1].changes)

    def test_zonder_herkomst_en_zonder_wijziging_geen_logregel(self) -> None:
        ingredient = Ingredient.objects.create(tenant=self.tenant, name="Testbloem")
        update_ingredient(ingredient, self.tenant)
        self.assertFalse(IngredientChangeLog.objects.exists())
