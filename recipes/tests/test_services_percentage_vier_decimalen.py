"""Percentages met vier decimalen: een getypt gewicht komt op kuipschaal exact terug.

Met twee decimalen werd 600 g zout op 29.761,90 g bloem bewaard als 2,02% en kwam terug
als 601,19 g. Oude snapshots (met "2.00") mogen daardoor niet gaan afwijken van live.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.serializers.recipe_crud import (
    RecipeComponentInputSerializer,
    RecipeIngredientInputSerializer,
)
from recipes.services.recept_versie import bouw_snapshot, kern, vergelijk_snapshots
from recipes.services.recipe_create import IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure


class PercentageVierDecimalenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Testbaguette", final_weight=Decimal("350"), input_mode="gram"
        )

    def test_gram_op_kuipschaal_wordt_een_percentage_dat_exact_terugrekent(self) -> None:
        update_recipe_structure(
            recipe=self.recipe,
            tenant=self.tenant,
            name=self.recipe.name,
            ingredient_inputs=[
                IngredientInput(
                    ingredient_name="Tarwebloem", amount_grams=Decimal("29761.90"), is_flour=True
                ),
                IngredientInput(ingredient_name="Zout", amount_grams=Decimal("600")),
            ],
            component_inputs=[],
            loaded_updated_at=self.recipe.updated_at,
        )
        zout = RecipeIngredient.objects.get(recipe=self.recipe, ingredient=self.zout)
        self.assertEqual(zout.percentage, Decimal("2.0160"))
        assert zout.percentage is not None
        terug = (zout.percentage / Decimal("100") * Decimal("29761.90")).quantize(Decimal("0.01"))
        self.assertEqual(terug, Decimal("600.00"))

    def test_model_bewaart_vier_decimalen(self) -> None:
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=self.zout, percentage=Decimal("65.0013")
        )
        opgeslagen = RecipeIngredient.objects.get(recipe=self.recipe, ingredient=self.zout)
        self.assertEqual(opgeslagen.percentage, Decimal("65.0013"))

    def test_serializers_nemen_vier_decimalen_aan_en_weigeren_vijf(self) -> None:
        for serializer_class, basis in (
            (RecipeIngredientInputSerializer, {"ingredient_name": "Zout"}),
            (RecipeComponentInputSerializer, {"child_recipe_id": 1}),
        ):
            goed = serializer_class(data={**basis, "percentage": "2.0160"})
            self.assertTrue(goed.is_valid(), goed.errors)
            self.assertEqual(goed.validated_data["percentage"], Decimal("2.0160"))
            self.assertFalse(serializer_class(data={**basis, "percentage": "2.01601"}).is_valid())

    def test_snapshot_van_voor_de_wijziging_blijft_gelijk_aan_live(self) -> None:
        """Een oude snapshot schreef "100.00"; live geeft de database nu 100.0000 terug."""
        kind = Recipe.objects.create(tenant=self.tenant, name="Testvoordeeg")
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=self.bloem, percentage=Decimal("100"), is_flour=True
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=self.zout, percentage=Decimal("2")
        )
        RecipeComposition.objects.create(
            parent_recipe=self.recipe, child_recipe=kind, percentage=Decimal("36")
        )
        nu = bouw_snapshot(self.recipe)
        self.assertEqual([r["percentage"] for r in nu["regels"]], ["100.00", "2.00"])
        self.assertEqual(nu["koppelingen"][0]["percentage"], "36.00")
        oud = {
            **nu,
            "regels": [
                {**r, "percentage": f"{Decimal(r['percentage']):.2f}"} for r in nu["regels"]
            ],
        }
        self.assertEqual(kern(oud), kern(nu))

    def test_snapshot_toont_fijnere_percentages_volledig(self) -> None:
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=self.zout, percentage=Decimal("2.0160")
        )
        self.assertEqual(bouw_snapshot(self.recipe)["regels"][0]["percentage"], "2.016")

    def test_fijner_genoteerd_percentage_is_geen_receptwijziging(self) -> None:
        """48.08 (oud, twee decimalen) en 48.0769 (zelfde grammen, vier decimalen) zijn gelijk."""

        def snap(pct: str) -> dict[str, object]:
            regel = {"ingredient_id": 1, "naam": "Water", "percentage": pct, "amount_grams": None}
            return {"recept": {}, "regels": [regel], "koppelingen": [], "stappen": []}

        self.assertEqual(vergelijk_snapshots(snap("48.08"), snap("48.0769")), [])
        self.assertEqual(len(vergelijk_snapshots(snap("48.08"), snap("48.0900"))), 1)
        self.assertEqual(len(vergelijk_snapshots(snap("48.0769"), snap("48.0800"))), 1)
