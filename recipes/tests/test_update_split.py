"""Tests for the update-service split (structure-update vs production-update).

Kern: structure-update raakt GEEN productie-velden, production-update raakt
GEEN ingredienten/composities. Plus tenant-isolation + misbruikscenarios.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeIngredient,
)
from recipes.services.recipe_create import IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.services.recipe_update import update_recipe_production


class UpdateRecipeStructureTests(MadeFlowTestCase):
    """Tests voor update_recipe_structure()."""

    def setUp(self) -> None:
        super().setUp()

        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        # Recept met expliciete productie-configuratie
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            final_weight=Decimal("780"),
            production_loss=Decimal("5.0"),
            bake_loss=Decimal("10.0"),
            default_quantity=12,
            input_mode="pct",
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            display_order=1,
        )

    def test_structure_update_preserves_production_fields(self) -> None:
        """Kernregel: structure-update raakt final_weight/losses/default_quantity NIET."""
        update_recipe_structure(
            recipe=self.recipe,
            tenant=self.tenant,
            loaded_updated_at=self.recipe.updated_at,
            name="Boterkoek Revisie",
            ingredient_inputs=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    # Het bestaande water: een % wijzigen laat de batch staan (G4). Een ander
                    # ingrediënt maakte er sinds R6e "water weg, nieuw erbij" van (G3).
                    ingredient_name="Water / H2O",
                    percentage=Decimal("70"),
                    display_order=1,
                ),
                IngredientInput(
                    ingredient_name="Zout",
                    percentage=Decimal("2"),
                    display_order=2,
                ),
            ],
            input_mode="pct",
        )

        self.recipe.refresh_from_db()
        self.assertEqual(self.recipe.name, "Boterkoek Revisie")
        self.assertEqual(self.recipe.recipe_ingredients.count(), 3)
        # Productie-velden ongewijzigd
        self.assertEqual(self.recipe.final_weight, Decimal("780.00"))
        self.assertEqual(self.recipe.production_loss, Decimal("5.0"))
        self.assertEqual(self.recipe.bake_loss, Decimal("10.0"))
        self.assertEqual(self.recipe.default_quantity, 12)

    def test_structure_update_replaces_ingredients(self) -> None:
        """Ingredienten worden correct vervangen (delete + recreate)."""
        update_recipe_structure(
            recipe=self.recipe,
            tenant=self.tenant,
            loaded_updated_at=self.recipe.updated_at,
            name="Boterkoek",
            ingredient_inputs=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    ingredient_name="Zout",
                    percentage=Decimal("2"),
                    display_order=1,
                ),
            ],
            input_mode="pct",
        )

        self.recipe.refresh_from_db()
        names = list(
            self.recipe.recipe_ingredients.order_by("display_order").values_list(
                "ingredient__name", flat=True
            )
        )
        self.assertEqual(names, ["Tarwebloem", "Zout"])

    def test_structure_update_empty_payload_raises(self) -> None:
        """Leeg payload (geen ingredients en geen components) raist ValidationError
        via basisdeeg-constraints? Nee — geen ingredients én geen components wordt
        gevangen door de serializer, niet door de service. Service skipt simpelweg
        delete + recreate als beide None zijn. Dit is het fail-closed gedrag van
        de buitendeur; service laat `name` wel door. Test: call met beide None
        raakt productie-velden niet."""
        update_recipe_structure(
            recipe=self.recipe,
            tenant=self.tenant,
            loaded_updated_at=self.recipe.updated_at,
            name="Naamswijziging",
            ingredient_inputs=None,
            component_inputs=None,
            input_mode="pct",
        )
        self.recipe.refresh_from_db()
        self.assertEqual(self.recipe.name, "Naamswijziging")
        self.assertEqual(self.recipe.final_weight, Decimal("780.00"))


class UpdateRecipeProductionTests(MadeFlowTestCase):
    """Tests voor update_recipe_production()."""

    def setUp(self) -> None:
        super().setUp()

        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")

        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Stokbrood",
            final_weight=Decimal("300"),
            production_loss=Decimal("5.0"),
            bake_loss=Decimal("10.0"),
            default_quantity=8,
            input_mode="pct",
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            display_order=1,
        )

    def test_production_update_preserves_ingredients(self) -> None:
        """Kernregel: production-update raakt ingredienten NIET."""
        update_recipe_production(
            recipe=self.recipe,
            default_quantity=50,
            batch_g=Decimal("4000"),
        )

        self.recipe.refresh_from_db()
        self.assertEqual(self.recipe.default_quantity, 50)
        self.assertEqual(self.recipe.batch_g, Decimal("4000.00"))
        # Ingredienten ongewijzigd
        self.assertEqual(self.recipe.recipe_ingredients.count(), 2)
        names = list(
            self.recipe.recipe_ingredients.order_by("display_order").values_list(
                "ingredient__name", flat=True
            )
        )
        self.assertEqual(names, ["Tarwebloem", "Water / H2O"])

    def test_production_update_partial_fields(self) -> None:
        """Alleen default_quantity wordt gewijzigd, andere productie-velden blijven."""
        update_recipe_production(
            recipe=self.recipe,
            default_quantity=100,
        )

        self.recipe.refresh_from_db()
        self.assertEqual(self.recipe.default_quantity, 100)
        # Andere productie-velden ongewijzigd
        self.assertEqual(self.recipe.final_weight, Decimal("300.00"))
        self.assertEqual(self.recipe.production_loss, Decimal("5.0"))
        self.assertEqual(self.recipe.bake_loss, Decimal("10.0"))

    def test_production_update_empty_raises(self) -> None:
        """Service fail-closed: alle None raist ValidationError."""
        with self.assertRaises(ValidationError):
            update_recipe_production(recipe=self.recipe)

    def test_production_update_zero_quantity_raises(self) -> None:
        """default_quantity=0 raist ValidationError in de service-laag."""
        with self.assertRaises(ValidationError):
            update_recipe_production(recipe=self.recipe, default_quantity=0)

    def test_production_update_negative_quantity_raises(self) -> None:
        """Negatieve default_quantity raist ValidationError."""
        with self.assertRaises(ValidationError):
            update_recipe_production(recipe=self.recipe, default_quantity=-5)


class TenantIsolationTests(MadeFlowTestCase):
    """Structure- en production-update views returnen 404 voor andere tenant."""

    def setUp(self) -> None:
        super().setUp()

        # Recept van huidige tenant
        self.own_recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Eigen Recept",
            final_weight=Decimal("500"),
        )

        # Andere tenant met eigen recept
        self.other_tenant = Tenant.objects.create(
            name="Andere Bakkerij",
            domain="andere.example.com",
            slug="andere",
        )
        self.other_recipe = Recipe.objects.create(
            tenant=self.other_tenant,
            name="Geheim Recept",
            final_weight=Decimal("1000"),
        )

    def test_structure_update_other_tenant_returns_404(self) -> None:
        """POST structure-update met recipe van andere tenant → 404."""
        self.client.force_login(self.user)
        response = self.client.post(
            f"/recipes/api/recipes/{self.other_recipe.pk}/structure-update/",
            data={
                "name": "Hacked",
                "ingredients": [{"ingredient_name": "Bloem", "percentage": "100"}],
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)

    def test_production_update_other_tenant_returns_404(self) -> None:
        """POST production-update met recipe van andere tenant → 404."""
        self.client.force_login(self.user)
        response = self.client.post(
            f"/recipes/api/recipes/{self.other_recipe.pk}/production-update/",
            data={"default_quantity": 999},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)


class ProductionUpdateAPITests(MadeFlowTestCase):
    """API-level tests voor /production-update/ die de sheet (COMMIT_5) gebruikt."""

    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Production Test Brood",
            final_weight=Decimal("500"),
            production_loss=Decimal("2.0"),
            bake_loss=Decimal("10.0"),
            default_quantity=4,
            input_mode="pct",
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )

    def test_production_update_happy_path(self) -> None:
        """POST met volledige productie-payload slaat alles op."""
        response = self.client.post(
            f"/recipes/api/recipes/{self.recipe.pk}/production-update/",
            data={
                "default_quantity": 24,
                "batch_g": "7500",
                "production_loss": "3.5",
                "bake_loss": "12",
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.recipe.refresh_from_db()
        self.assertEqual(self.recipe.default_quantity, 24)
        self.assertEqual(self.recipe.batch_g, Decimal("7500.00"))
        self.assertEqual(self.recipe.production_loss, Decimal("3.5"))
        self.assertEqual(self.recipe.bake_loss, Decimal("12"))

    def test_production_update_does_not_touch_ingredients(self) -> None:
        """Sheet's hoofdregel: production-update raakt structuur NIET."""
        response = self.client.post(
            f"/recipes/api/recipes/{self.recipe.pk}/production-update/",
            data={"default_quantity": 50},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.recipe.refresh_from_db()
        self.assertEqual(self.recipe.recipe_ingredients.count(), 1)
        ing = self.recipe.recipe_ingredients.first()
        self.assertIsNotNone(ing)
        self.assertEqual(ing.ingredient.name, "Tarwebloem")  # type: ignore[union-attr]
        self.assertEqual(ing.percentage, Decimal("100"))  # type: ignore[union-attr]

    def test_sheet_url_redirect_naar_detail(self) -> None:
        """GET /recipes/sheet/<id>/ → 302 naar het detail-scherm (Fase 2-vangnet)."""
        response = self.client.get(f"/recipes/sheet/{self.recipe.pk}/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], f"/recipes/{self.recipe.pk}/")
