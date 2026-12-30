"""Tests for the bulk sync endpoint and check_stale_products management command."""

from __future__ import annotations

import json
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from alerts.models import Alert
from alerts.services import AlertService
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient


class _SyncTestMixin:
    """Shared recipe/product setup for sync tests."""

    def _create_recipe_with_ingredients(self) -> Recipe:
        recipe = Recipe.objects.create(
            tenant=self.tenant,  # type: ignore[attr-defined]
            name="Sync Testbrood",
            final_weight=Decimal("800"),
        )
        flour, _ = Ingredient.objects.update_or_create(
            tenant=self.tenant,  # type: ignore[attr-defined]
            name="SyncTest Tarwebloem",
            defaults={
                "allergens": ["gluten"],
                "energy_kj": Decimal("1418"),
                "fat": Decimal("1.0"),
                "saturated_fat": Decimal("0.15"),
                "carbohydrates": Decimal("72.0"),
                "sugars": Decimal("0.7"),
                "protein": Decimal("10.0"),
                "salt": Decimal("0.01"),
            },
        )
        water, _ = Ingredient.objects.update_or_create(
            tenant=self.tenant,  # type: ignore[attr-defined]
            name="SyncTest Water",
            defaults={
                "allergen_free": True,
                "energy_kj": Decimal("0"),
                "fat": Decimal("0"),
                "saturated_fat": Decimal("0"),
                "carbohydrates": Decimal("0"),
                "sugars": Decimal("0"),
                "protein": Decimal("0"),
                "salt": Decimal("0"),
            },
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=flour,
            percentage=Decimal("100"),
            is_flour=True,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=water,
            percentage=Decimal("60"),
        )
        return recipe


class SyncAllProductsEndpointTest(_SyncTestMixin, MadeFlowTestCase):
    """POST /recipes/api/recipes/<id>/sync-all-products/"""

    def setUp(self) -> None:
        super().setUp()
        self.recipe = self._create_recipe_with_ingredients()
        self.p1 = Product.objects.create(tenant=self.tenant, name="Brood A", recipe=self.recipe)
        self.p2 = Product.objects.create(tenant=self.tenant, name="Brood B", recipe=self.recipe)
        self.p3 = Product.objects.create(tenant=self.tenant, name="Brood C", recipe=self.recipe)

    def _url(self, recipe_id: int | None = None) -> str:
        return reverse(
            "recipes:api_recipe_sync_all_products",
            args=[recipe_id or self.recipe.pk],
        )

    def test_syncs_ingredients_allergens_nutrition_to_all_products(self) -> None:
        resp = self.client.post(self._url())
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["synced_count"], 3)
        self.assertEqual(sorted(data["products"]), ["Brood A", "Brood B", "Brood C"])

        for product in Product.objects.filter(recipe=self.recipe):
            product.refresh_from_db()
            # ingredients_text should contain flour and water
            self.assertIn("tarwebloem", product.ingredients_text.lower())
            self.assertIn("water", product.ingredients_text.lower())
            # allergens from flour
            self.assertIn("gluten", product.allergens)
            # nutrition should be populated
            self.assertIsNotNone(product.energy_kj)
            self.assertIsNotNone(product.fat)
            self.assertIsNotNone(product.saturated_fat)
            self.assertIsNotNone(product.carbohydrates)
            self.assertIsNotNone(product.sugars)
            self.assertIsNotNone(product.protein)
            self.assertIsNotNone(product.salt)
            # recipe_synced_at should be set
            self.assertIsNotNone(product.recipe_synced_at)

    def test_sync_laat_de_zichtbaarheid_staan(self) -> None:
        """Pain Sportif (10 dec 2026): syncen vult tekst en voeding, nooit de zichtbaarheid."""
        self.p1.hide_from_webshop = True
        self.p1.save(update_fields=["hide_from_webshop"])
        self.p2.is_active = False
        self.p2.save(update_fields=["is_active"])

        resp = self.client.post(self._url())
        self.assertEqual(resp.status_code, 200)

        self.p1.refresh_from_db()
        self.p2.refresh_from_db()
        self.p3.refresh_from_db()
        self.assertIn("tarwebloem", self.p1.ingredients_text.lower())
        self.assertTrue(self.p1.hide_from_webshop)
        self.assertFalse(self.p2.is_active)
        self.assertFalse(self.p3.hide_from_webshop)

    def test_no_nutrition_when_recipe_has_no_final_weight(self) -> None:
        self.recipe.final_weight = None
        self.recipe.save(update_fields=["final_weight"])

        resp = self.client.post(self._url())
        self.assertEqual(resp.status_code, 200)

        self.p1.refresh_from_db()
        # ingredients_text should still be set (percentage fallback)
        self.assertTrue(len(self.p1.ingredients_text) > 0)
        # allergens should still be set
        self.assertIn("gluten", self.p1.allergens)
        # nutrition should be None
        self.assertIsNone(self.p1.energy_kj)
        self.assertIsNone(self.p1.fat)

    def test_marks_related_alerts_as_read(self) -> None:
        AlertService.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Test alert",
            message="Test",
            related_object_type="recipe",
            related_object_id=self.recipe.pk,
        )
        self.assertEqual(
            Alert.objects.filter(
                tenant=self.tenant, related_object_id=self.recipe.pk, is_read=False
            ).count(),
            1,
        )

        resp = self.client.post(self._url())
        self.assertEqual(resp.status_code, 200)

        self.assertEqual(
            Alert.objects.filter(
                tenant=self.tenant, related_object_id=self.recipe.pk, is_read=False
            ).count(),
            0,
        )

    def test_recipe_not_found_returns_404(self) -> None:
        resp = self.client.post(self._url(recipe_id=99999))
        self.assertEqual(resp.status_code, 404)

    def test_recipe_with_no_products_returns_zero(self) -> None:
        empty_recipe = Recipe.objects.create(tenant=self.tenant, name="Leeg recept")
        resp = self.client.post(self._url(recipe_id=empty_recipe.pk))
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["synced_count"], 0)
        self.assertEqual(data["products"], [])


@override_settings(ALLOWED_HOSTS=["*"])
class SyncAllProductsTenantIsolationTest(_SyncTestMixin, TwoTenantTestCase):
    """Tenant isolation: cannot sync products of another tenant's recipe."""

    BO_HOST_A = f"backoffice.{TwoTenantTestCase.TENANT_DOMAIN}"
    BO_HOST_B = f"backoffice.{TwoTenantTestCase.OTHER_DOMAIN}"

    def setUp(self) -> None:
        super().setUp()
        # Recipe belongs to other_tenant
        self.other_recipe = Recipe.objects.create(
            tenant=self.other_tenant,
            name="Andermans Brood",
            final_weight=Decimal("500"),
        )
        self.other_product = Product.objects.create(
            tenant=self.other_tenant,
            name="Andermans Product",
            recipe=self.other_recipe,
        )

    def test_cannot_sync_other_tenants_recipe(self) -> None:
        url = reverse(
            "recipes:api_recipe_sync_all_products",
            args=[self.other_recipe.pk],
        )
        resp = self.client.post(url, HTTP_HOST=self.BO_HOST_A)
        self.assertEqual(resp.status_code, 404)

        # Product should be untouched
        self.other_product.refresh_from_db()
        self.assertIsNone(self.other_product.recipe_synced_at)


class CheckStaleProductsCommandTest(_SyncTestMixin, MadeFlowTestCase):
    """Management command check_stale_products."""

    def setUp(self) -> None:
        super().setUp()
        self.recipe = self._create_recipe_with_ingredients()
        self.stale_product = Product.objects.create(
            tenant=self.tenant,
            name="Stale Product",
            recipe=self.recipe,
            recipe_synced_at=None,
        )

    def test_creates_alert_for_stale_product(self) -> None:
        out = StringIO()
        call_command("check_stale_products", stdout=out)

        alerts = Alert.objects.filter(
            tenant=self.tenant,
            alert_type="recipe_changed",
            related_object_type="recipe",
            related_object_id=self.recipe.pk,
        )
        self.assertEqual(alerts.count(), 1)
        self.assertIn(self.recipe.name, alerts.first().title)  # type: ignore[union-attr]

    def test_tenant_filter(self) -> None:
        out = StringIO()
        call_command("check_stale_products", "--tenant", self.tenant.slug, stdout=out)

        alerts = Alert.objects.filter(
            tenant=self.tenant,
            alert_type="recipe_changed",
        )
        self.assertEqual(alerts.count(), 1)

    def test_no_alert_for_synced_product(self) -> None:
        from django.utils import timezone

        self.stale_product.recipe_synced_at = timezone.now()
        self.stale_product.save(update_fields=["recipe_synced_at"])

        out = StringIO()
        call_command("check_stale_products", stdout=out)

        self.assertEqual(Alert.objects.filter(alert_type="recipe_changed").count(), 0)
