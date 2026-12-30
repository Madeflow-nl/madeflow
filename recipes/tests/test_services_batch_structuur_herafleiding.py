"""Herafleiding van het stuksgewicht bij een structuur-save (COMMIT_4).

De getypte grammen zijn het anker van een batch-recept: wijzigt de structuur,
dan moet final_weight meebewegen via dezelfde pure functie
(``derive_final_weight``, getest in test_services_batch_yield.py). Hier de
integratie: meebewegen, per-stuk onaangeraakt, en fail-closed weigeren
(volledige rollback) als de laatste gram-regel verdwijnt.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.services.recipe_update import update_recipe_production


class StructuurHerafleidingBatchTests(MadeFlowTestCase):
    """Structuur-save op een batch-recept leidt het stuksgewicht opnieuw af."""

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
        # Batch-modus aanzetten via het productie-pad (COMMIT_3): 42 stuks.
        update_recipe_production(self.recept, batch_invoer=True, default_quantity=42)
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.final_weight, Decimal("92.17"))

    def _structuur_save(self, recipe: Recipe, grammen: Decimal | None) -> None:
        """Structuur-save met 1 gram-regel (of pct-only bij grammen=None)."""
        if grammen is None:
            inputs = [IngredientInput(ingredient_name="Batch-bloem", percentage=Decimal("100"))]
        else:
            inputs = [
                IngredientInput(
                    ingredient_name="Batch-bloem", amount_grams=grammen, input_mode="gram"
                )
            ]
        update_recipe_structure(
            recipe=recipe,
            tenant=self.tenant,
            name=recipe.name,
            ingredient_inputs=inputs,
            input_mode="gram" if grammen is not None else "pct",
            loaded_updated_at=recipe.updated_at + timedelta(seconds=1),
        )

    def test_gram_wijziging_beweegt_stuksgewicht_mee(self) -> None:
        """Spec-case: 4.389 -> 4.600 g, final_weight volgt de nieuwe grammen."""
        self._structuur_save(self.recept, Decimal("4600"))
        self.recept.refresh_from_db()
        # 4600 x 0,98 x 0,90 / 42 = 96,6 -> 96,60
        self.assertEqual(self.recept.final_weight, Decimal("96.60"))

    def test_per_stuk_recept_blijft_onaangeraakt(self) -> None:
        """V-gram (R6e): ook per stuk is de batch de som en volgt het stuk (tot R16); eerder bleef
        het stuk staan en schaalde de batch terug."""
        per_stuk = Recipe.objects.create(
            tenant=self.tenant, name="Vloerbrood", final_weight=Decimal("780")
        )
        RecipeIngredient.objects.create(
            recipe=per_stuk, ingredient=self.bloem, amount_grams=Decimal("500")
        )
        self._structuur_save(per_stuk, Decimal("600"))
        per_stuk.refresh_from_db()
        self.assertEqual(per_stuk.batch_g, Decimal("600.00"))
        verlies = 1 / (
            (1 - self.tenant.default_production_loss / 100)
            * (1 - self.tenant.default_bake_loss / 100)
        )
        self.assertEqual(
            per_stuk.final_weight,
            (Decimal("600") / verlies).quantize(Decimal("0.01")),
        )

    def test_batch_subrecept_via_ouder_bewerkt_wordt_herafgeleid(self) -> None:
        """Koude-blik-gat: inline kind-bewerking via de ouder moet het afgeleide
        stuksgewicht van een batch-kind meebewegen, niet stil laten verouderen."""
        kind = Recipe.objects.create(
            tenant=self.tenant,
            name="Amandelspijs",
            production_loss=Decimal("2"),
            bake_loss=Decimal("10"),
        )
        RecipeIngredient.objects.create(
            recipe=kind, ingredient=self.bloem, amount_grams=Decimal("4389")
        )
        update_recipe_production(kind, batch_invoer=True, default_quantity=42)
        ouder = Recipe.objects.create(tenant=self.tenant, name="Kerstbrood")
        RecipeComposition.objects.create(
            parent_recipe=ouder,
            child_recipe=kind,
            role="voorbereiding",
            amount_grams=Decimal("500"),
            display_order=0,
        )
        ouder.refresh_from_db()
        # Zoals de echte client: de structuur (incl. component-link) mee, plus
        # de gewijzigde kind-inhoud met nieuwe grammen.
        update_recipe_structure(
            recipe=ouder,
            tenant=self.tenant,
            name=ouder.name,
            ingredient_inputs=[],
            component_inputs=[
                ComponentInput(
                    child_recipe_id=kind.id,
                    role="voorbereiding",
                    amount_grams=Decimal("500"),
                    display_order=0,
                )
            ],
            input_mode="gram",
            modified_child_recipes=[
                {
                    "recipe_id": kind.id,
                    "ingredients": [
                        {
                            "ingredient_id": self.bloem.id,
                            "amount_grams": "4600",
                            "is_flour": False,
                        }
                    ],
                }
            ],
            loaded_updated_at=ouder.updated_at + timedelta(seconds=1),
        )
        kind.refresh_from_db()
        # 4600 x 0,98 x 0,90 / 42 = 96,6 -> 96,60 (zelfde golden als de parent-case)
        self.assertEqual(kind.final_weight, Decimal("96.60"))

    def test_laatste_gram_regel_weg_wordt_geweigerd_met_rollback(self) -> None:
        """Misbruikscenario spec: pct-only geworden batch-recept = weigeren, nooit stil 0."""
        oude_naam = self.recept.name
        self.recept.name = "Boterkoek pct"
        with self.assertRaises(ValidationError):
            self._structuur_save(self.recept, None)
        self.recept.refresh_from_db()
        # Volledige rollback: naam, grammen en stuksgewicht staan er nog zoals voor de save.
        self.assertEqual(self.recept.name, oude_naam)
        self.assertEqual(self.recept.final_weight, Decimal("92.17"))
        self.assertTrue(self.recept.batch_invoer)
        regel = self.recept.recipe_ingredients.get()
        self.assertEqual(regel.amount_grams, Decimal("4389"))
