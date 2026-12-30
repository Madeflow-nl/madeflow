"""Save roundtrip tests voor preparation_steps via de wizard-endpoints.

Dicht de bekende gap: `buildSavePayload` stuurde tot COMMIT_4 nog geen
preparation_steps mee. Deze tests valideren dat de backend steps
accepteert via create én structure-update, en dat de steps bij
structure-update daadwerkelijk vervangen worden.

Gesplitst uit test_update_split.py om onder de 400-regel file-size
budget te blijven.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient


class PreparationStepsRoundtripTests(MadeFlowTestCase):
    """Roundtrip van preparation_steps via create en structure-update."""

    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)

    def test_create_recipe_with_preparation_steps(self) -> None:
        """POST /create/ met preparation_steps slaat de steps op."""
        response = self.client.post(
            "/recipes/api/recipes/create/",
            data={
                "name": "Rustic Brood",
                "default_quantity": 4,
                "input_mode": "pct",
                "ingredients": [
                    {"ingredient_name": "Tarwebloem", "percentage": "100", "is_flour": True},
                    {"ingredient_name": "Water", "percentage": "65"},
                ],
                "preparation_steps": [
                    {"instruction": "Autolyse 30 min", "duration_minutes": 30},
                    {"instruction": "Vouwen elke 30 min", "duration_minutes": 120},
                    {"instruction": "Bakken", "duration_minutes": 45, "temperature": 230},
                ],
            },
            content_type="application/json",
        )
        self.assertIn(response.status_code, (200, 201), response.content)
        recipe = Recipe.objects.get(name="Rustic Brood", tenant=self.tenant)
        steps = list(recipe.preparation_steps.order_by("display_order"))
        self.assertEqual(len(steps), 3)
        self.assertEqual(steps[0].instruction, "Autolyse 30 min")
        self.assertEqual(steps[0].duration_minutes, 30)
        self.assertEqual(steps[2].temperature, 230)

    def test_structure_update_replaces_preparation_steps(self) -> None:
        """POST /structure-update/ vervangt bestaande steps."""
        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Baguette",
            final_weight=Decimal("300"),
            production_loss=Decimal("5.0"),
            bake_loss=Decimal("10.0"),
            default_quantity=8,
            input_mode="pct",
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        # Seed initial steps.
        from recipes.models import PreparationStep

        PreparationStep.objects.create(
            recipe=recipe,
            instruction="Oude stap 1",
            display_order=0,
        )

        response = self.client.post(
            f"/recipes/api/recipes/{recipe.pk}/structure-update/",
            data={
                "name": "Baguette",
                "loaded_updated_at": recipe.updated_at.isoformat(),
                "input_mode": "pct",
                "ingredients": [
                    {"ingredient_name": "Tarwebloem", "percentage": "100", "is_flour": True},
                ],
                "preparation_steps": [
                    {"instruction": "Nieuwe stap A", "duration_minutes": 15},
                    {"instruction": "Nieuwe stap B"},
                ],
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        recipe.refresh_from_db()
        steps = list(recipe.preparation_steps.order_by("display_order"))
        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0].instruction, "Nieuwe stap A")
        self.assertEqual(steps[0].duration_minutes, 15)
        self.assertEqual(steps[1].instruction, "Nieuwe stap B")

    def test_structure_update_preserves_production_fields_via_api(self) -> None:
        """End-to-end: structure-update via API raakt productie-velden niet.

        Dekt de service-regel op view-niveau: ook als de wizard per ongeluk
        productie-velden in de payload zou zetten, worden ze door de
        serializer genegeerd en blijven de DB-velden ongewijzigd.
        """
        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Stokbrood",
            final_weight=Decimal("300"),
            production_loss=Decimal("5.0"),
            bake_loss=Decimal("10.0"),
            default_quantity=8,
            input_mode="pct",
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )

        response = self.client.post(
            f"/recipes/api/recipes/{recipe.pk}/structure-update/",
            data={
                "name": "Stokbrood Revisie",
                "loaded_updated_at": recipe.updated_at.isoformat(),
                "input_mode": "pct",
                "ingredients": [
                    {"ingredient_name": "Tarwebloem", "percentage": "100", "is_flour": True},
                ],
                # Attempt to sneak production fields in — serializer
                # drops them silently.
                "final_weight": "9999",
                "production_loss": "99",
                "bake_loss": "99",
                "default_quantity": 999,
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        recipe.refresh_from_db()
        self.assertEqual(recipe.name, "Stokbrood Revisie")
        self.assertEqual(recipe.final_weight, Decimal("300.00"))
        self.assertEqual(recipe.production_loss, Decimal("5.0"))
        self.assertEqual(recipe.bake_loss, Decimal("10.0"))
        self.assertEqual(recipe.default_quantity, 8)
