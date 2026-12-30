"""Weekwater-vlag + hydratatie-totaal-formule (COMMIT_8).

Weekwater = water dat in een soaker/weking zit en niet meetelt voor de
werkende hydratatie. De bakker markeert (zoals de importer-knop), het
systeem raadt niet. De totaal-formule: al het werkende water door al het
meel, over hoofddeeg PLUS subrecepten, exclusief weekwater-regels.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recipe_detail_context import recipe_detail_context
from recipes.services.recipe_import.confirm import _to_ingredient


class HydrationSummaryTests(MadeFlowTestCase):
    """Totaal-hydratatie in recipe_detail_context, excl. weekwater."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem W", category="meel")
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="Water W", category="vloeistof"
        )

    def _row(
        self,
        recipe: Recipe,
        ingredient: Ingredient,
        grams: str,
        *,
        is_flour: bool = False,
        is_weekwater: bool = False,
        order: int = 0,
    ) -> RecipeIngredient:
        return RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ingredient,
            amount_grams=Decimal(grams),
            input_mode="gram",
            is_flour=is_flour,
            is_weekwater=is_weekwater,
            display_order=order,
        )

    def _acceptance_recipe(self) -> Recipe:
        """Het sessie-voorbeeld: hoofddeeg 6.500/10.000 + starter 1.000/1.000."""
        starter = Recipe.objects.create(tenant=self.tenant, name="W Starter", input_mode="gram")
        self._row(starter, self.bloem, "1000", is_flour=True)
        self._row(starter, self.water, "1000", order=1)

        root = Recipe.objects.create(
            tenant=self.tenant,
            name="W Brood",
            input_mode="gram",
            final_weight=Decimal("18500"),
            default_quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        self._row(root, self.bloem, "10000", is_flour=True)
        self._row(root, self.water, "6500", order=1)
        RecipeComposition.objects.create(
            parent_recipe=root,
            child_recipe=starter,
            role="voorbereiding",
            amount_grams=Decimal("2000"),
            display_order=0,
        )
        return root

    def _summary(self, recipe: Recipe) -> dict[str, Any] | None:
        summary: dict[str, Any] | None = recipe_detail_context(recipe, self.tenant)[
            "hydration_summary"
        ]
        return summary

    def test_totaal_formule_subrecept_water_telt_mee(self) -> None:
        root = self._acceptance_recipe()

        summary = self._summary(root)

        # 7.500 water / 11.000 meel = 68,2% (totaal-formule over de hele boom).
        self.assertIsNotNone(summary)
        assert summary is not None
        self.assertEqual(summary["percentage"], "68.2")
        self.assertFalse(summary["has_weekwater"])

    def test_weekwater_telt_niet_mee(self) -> None:
        root = self._acceptance_recipe()
        # 500 g van het hoofddeeg-water wordt een aparte weekwater-regel.
        RecipeIngredient.objects.filter(recipe=root, ingredient=self.water).update(
            amount_grams=Decimal("6000")
        )
        self._row(root, self.water, "500", is_weekwater=True, order=2)
        # final_weight blijft 18500: zelfde deeg, andere markering.

        summary = self._summary(root)

        # (6.000 + 1.000) / 11.000 = 63,6%; weekwater apart zichtbaar.
        self.assertIsNotNone(summary)
        assert summary is not None
        self.assertEqual(summary["percentage"], "63.6")
        self.assertTrue(summary["has_weekwater"])
        self.assertEqual(summary["weekwater_grams"], "500")

    def test_procentrecept_met_verouderde_grammen_telt_weekwater_per_regel(self) -> None:
        """Weekwater per regel uit de motor, niet via een verhouding van grammen en procenten.

        Een procentregel kan nog oude grammen dragen; die mogen het weekwater niet verdelen.
        """
        root = Recipe.objects.create(
            tenant=self.tenant,
            name="W Procent",
            input_mode="pct",
            rekenwijze="pct",
            final_weight=Decimal("1700"),
            default_quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        for order, (ing, pct, grams, flour, ww) in enumerate(
            [
                (self.bloem, "100", None, True, False),
                (self.water, "60", "100", False, False),  # 100 g is verouderd
                (self.water, "10", None, False, True),
            ]
        ):
            RecipeIngredient.objects.create(
                recipe=root,
                ingredient=ing,
                percentage=Decimal(pct),
                amount_grams=Decimal(grams) if grams else None,
                input_mode="pct",
                is_flour=flour,
                is_weekwater=ww,
                display_order=order,
            )

        summary = self._summary(root)

        # 1.700 g deeg = 170%: 1.000 g meel, 600 g water, 100 g weekwater.
        assert summary is not None
        self.assertEqual(summary["percentage"], "60.0")
        self.assertEqual(summary["weekwater_grams"], "100")

    def test_geen_meel_geeft_none_geen_deling_door_nul(self) -> None:
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="W Zonder Meel",
            input_mode="gram",
            final_weight=Decimal("500"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        self._row(recipe, self.water, "500")

        self.assertIsNone(self._summary(recipe))

    def test_zonder_final_weight_rekent_op_de_batch(self) -> None:
        """R16a: zonder stuksgewicht de hydratatie van de batch (tot R16a: None)."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="W Kaal", input_mode="gram")
        self._row(recipe, self.bloem, "1000", is_flour=True)
        self._row(recipe, self.water, "650", order=1)

        summary = self._summary(recipe)
        assert summary is not None
        self.assertEqual(Decimal(summary["percentage"]), Decimal("65"))

    def test_zonder_enig_gewicht_geen_500(self) -> None:
        recipe = Recipe.objects.create(tenant=self.tenant, name="W Leeg", input_mode="pct")

        # Geen batch en geen stuk: fail-safe None, geen exception.
        self.assertIsNone(self._summary(recipe))


class WeekwaterVlagKetenTests(TwoTenantTestCase):
    """De vlag reist door structure-update en het detail-antwoord (round-trip)."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem K", category="meel")
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="Water K", category="vloeistof"
        )
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="K Brood", input_mode="gram")

    def _structure_payload(self, weekwater: bool) -> dict[str, Any]:
        self.recipe.refresh_from_db()
        return {
            "name": "K Brood",
            "loaded_updated_at": self.recipe.updated_at.isoformat(),
            "input_mode": "gram",
            "ingredients": [
                {
                    "ingredient_name": "Bloem K",
                    "amount_grams": "1000",
                    "input_mode": "gram",
                    "is_flour": True,
                    "display_order": 0,
                },
                {
                    "ingredient_name": "Water K",
                    "amount_grams": "500",
                    "input_mode": "gram",
                    "is_flour": False,
                    "is_weekwater": weekwater,
                    "display_order": 1,
                },
            ],
        }

    def test_vlag_round_trip_en_blijft_staan_bij_heropslaan(self) -> None:
        url = f"/recipes/api/recipes/{self.recipe.id}/structure-update/"

        response = self.client.post(
            url, self._structure_payload(True), content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        row = RecipeIngredient.objects.get(recipe=self.recipe, ingredient__name="Water K")
        self.assertTrue(row.is_weekwater)

        # Detail-antwoord draagt de vlag (de client stuurt hem daardoor terug).
        detail = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/").json()
        water_row = next(i for i in detail["ingredients"] if i["name"] == "Water K")
        self.assertTrue(water_row["is_weekwater"])

        # Opnieuw opslaan met dezelfde payload: vlag blijft staan (geen stille
        # reset). Structure-update herbouwt de rijen, dus opnieuw opzoeken.
        response = self.client.post(
            url, self._structure_payload(True), content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        row = RecipeIngredient.objects.get(recipe=self.recipe, ingredient__name="Water K")
        self.assertTrue(row.is_weekwater)

    def test_recept_andere_tenant_blijft_geweigerd(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="K Vreemd", input_mode="gram")

        response = self.client.post(
            f"/recipes/api/recipes/{vreemd.id}/structure-update/",
            self._structure_payload(True),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(RecipeIngredient.objects.filter(recipe=vreemd).exists())


class ImportConfirmWeekwaterTests(MadeFlowTestCase):
    """De review-markering (is_soak) landt bij confirm in de persistente vlag."""

    def test_to_ingredient_neemt_is_soak_over_als_is_weekwater(self) -> None:
        ingredient_input = _to_ingredient(
            {
                "ingredient_name": "Water",
                "amount_grams": "300",
                "is_flour": False,
                "is_soak": True,
            },
            display_order=1,
        )
        self.assertTrue(ingredient_input.is_weekwater)

    def test_zonder_markering_default_false(self) -> None:
        ingredient_input = _to_ingredient(
            {"ingredient_name": "Water", "amount_grams": "300", "is_flour": False},
            display_order=1,
        )
        self.assertFalse(ingredient_input.is_weekwater)
