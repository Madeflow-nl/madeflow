"""Service-vangnet-tests batch_invoer in update_recipe_production (COMMIT_3).

ADR-0002 regel 2: de service herhaalt de voordeur-regels fail-closed voor
callers die de serializer overslaan. De afleiding zelf is getest in
test_services_batch_yield.py; hier de integratie en de weigeringen.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.recipe_update import update_recipe_production


class UpdateRecipeProductionBatchTests(MadeFlowTestCase):
    """Batch-modus door de service: afleiden, herafleiden en weigeren."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Batch-bloem", category="meel"
        )
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            production_loss=Decimal("2"),
            bake_loss=Decimal("10"),
        )
        RecipeIngredient.objects.create(
            recipe=self.recept, ingredient=self.bloem, amount_grams=Decimal("4389")
        )

    def test_batch_aanzetten_leidt_final_weight_af(self) -> None:
        update_recipe_production(self.recept, batch_invoer=True, default_quantity=42)
        self.recept.refresh_from_db()
        self.assertTrue(self.recept.batch_invoer)
        self.assertEqual(self.recept.final_weight, Decimal("92.17"))

    def test_opbrengst_wijzigen_leidt_opnieuw_af(self) -> None:
        update_recipe_production(self.recept, batch_invoer=True, default_quantity=42)
        update_recipe_production(self.recept, default_quantity=30)
        self.recept.refresh_from_db()
        # 4389 x 0,98 x 0,90 / 30 = 129,036... -> 129,04
        self.assertEqual(self.recept.final_weight, Decimal("129.04"))

    def test_batch_met_final_weight_wordt_fail_closed_geweigerd(self) -> None:
        """R16e: de service kent geen stuksgewicht meer als invoer (ook niet per batch)."""
        from recipes.services.recept_opslaan import sla_recept_op

        with self.assertRaises(ValidationError):
            sla_recept_op(
                self.recept,
                self.tenant,
                None,
                {"batch_invoer": True, "final_weight": Decimal("95")},
                loaded_updated_at=self.recept.updated_at,
            )
        self.recept.refresh_from_db()
        self.assertFalse(self.recept.batch_invoer)

    def test_final_weight_input_op_al_batch_recept_wordt_geweigerd(self) -> None:
        """Ook zonder batch_invoer in de payload: een batch-recept weigert final_weight."""
        from recipes.services.recept_opslaan import sla_recept_op

        update_recipe_production(self.recept, batch_invoer=True, default_quantity=42)
        self.recept.refresh_from_db()
        with self.assertRaises(ValidationError):
            sla_recept_op(
                self.recept,
                self.tenant,
                None,
                {"final_weight": Decimal("95")},
                loaded_updated_at=self.recept.updated_at,
            )

    def test_batch_aanzetten_op_pct_only_recept_slaat_niets_op(self) -> None:
        pct_recept = Recipe.objects.create(tenant=self.tenant, name="Pct-deeg")
        RecipeIngredient.objects.create(
            recipe=pct_recept, ingredient=self.bloem, percentage=Decimal("100")
        )
        with self.assertRaises(ValidationError):
            update_recipe_production(pct_recept, batch_invoer=True, default_quantity=10)
        pct_recept.refresh_from_db()
        self.assertFalse(pct_recept.batch_invoer)
        self.assertIsNone(pct_recept.final_weight)

    def test_batch_uitzetten_laat_final_weight_staan(self) -> None:
        """Aan-en-weer-uit verminkt niets: de laatste afgeleide waarde blijft."""
        update_recipe_production(self.recept, batch_invoer=True, default_quantity=42)
        update_recipe_production(self.recept, batch_invoer=False)
        self.recept.refresh_from_db()
        self.assertFalse(self.recept.batch_invoer)
        self.assertEqual(self.recept.final_weight, Decimal("92.17"))
        # Per stuk typt de bakker daarna de batch (R16e); het stuk volgt: 4389 x 0,98 x 0,90 / 42.
        update_recipe_production(self.recept, batch_g=Decimal("4389"))
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.final_weight, Decimal("92.17"))
