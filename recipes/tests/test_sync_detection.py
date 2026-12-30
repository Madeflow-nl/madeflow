from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase

from alerts.models import Alert
from core.models import Tenant
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.sync_detection import check_stale_products, create_stale_alerts


class CheckStaleProductsTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="SyncDet Brood")
        self.flour, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant, name="SyncDet Bloem", defaults={"allergens": ["gluten"]}
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=self.flour, percentage=Decimal("100")
        )

    def test_finds_product_without_synced_at(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="SyncDet P1", recipe=self.recipe, recipe_synced_at=None
        )
        stale = check_stale_products(self.recipe)
        self.assertEqual(stale, [product])

    def test_finds_product_with_outdated_synced_at(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="SyncDet P2",
            recipe=self.recipe,
            recipe_synced_at=self.recipe.updated_at - timedelta(seconds=1),
        )
        stale = check_stale_products(self.recipe)
        self.assertEqual(stale, [product])

    def test_ignores_up_to_date_product(self) -> None:
        Product.objects.create(
            tenant=self.tenant,
            name="SyncDet P3",
            recipe=self.recipe,
            recipe_synced_at=self.recipe.updated_at + timedelta(seconds=1),
        )
        stale = check_stale_products(self.recipe)
        self.assertEqual(stale, [])

    def test_ignores_unlinked_product(self) -> None:
        Product.objects.create(tenant=self.tenant, name="SyncDet P4", recipe=None)
        stale = check_stale_products(self.recipe)
        self.assertEqual(stale, [])


class CreateStaleAlertsTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="SyncDet AlertRecept")
        self.product = Product.objects.create(
            tenant=self.tenant, name="SyncDet AP1", recipe=self.recipe, recipe_synced_at=None
        )

    def test_creates_alert(self) -> None:
        count = create_stale_alerts(self.recipe, [self.product], self.tenant)
        self.assertEqual(count, 1)
        alert = Alert.objects.get(
            tenant=self.tenant, related_object_type="recipe", related_object_id=self.recipe.pk
        )
        self.assertEqual(alert.alert_type, "recipe_changed")
        self.assertIn(self.recipe.name, alert.title)

    def test_deduplication_skips_existing_unread(self) -> None:
        create_stale_alerts(self.recipe, [self.product], self.tenant)
        count = create_stale_alerts(self.recipe, [self.product], self.tenant)
        self.assertEqual(count, 0)
        self.assertEqual(
            Alert.objects.filter(
                related_object_type="recipe", related_object_id=self.recipe.pk
            ).count(),
            1,
        )

    def test_creates_new_alert_after_previous_read(self) -> None:
        create_stale_alerts(self.recipe, [self.product], self.tenant)
        Alert.objects.filter(related_object_type="recipe", related_object_id=self.recipe.pk).update(
            is_read=True
        )
        count = create_stale_alerts(self.recipe, [self.product], self.tenant)
        self.assertEqual(count, 1)
        self.assertEqual(
            Alert.objects.filter(
                related_object_type="recipe", related_object_id=self.recipe.pk
            ).count(),
            2,
        )

    def test_empty_stale_list_creates_nothing(self) -> None:
        count = create_stale_alerts(self.recipe, [], self.tenant)
        self.assertEqual(count, 0)


class IsRecipeStalePropertyTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="SyncDet PropRecept")

    def test_false_without_recipe(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="SyncDet NR1", recipe=None)
        self.assertFalse(product.is_recipe_stale)

    def test_true_when_never_synced(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="SyncDet NR2", recipe=self.recipe, recipe_synced_at=None
        )
        self.assertTrue(product.is_recipe_stale)

    def test_true_when_synced_before_update(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="SyncDet NR3",
            recipe=self.recipe,
            recipe_synced_at=self.recipe.updated_at - timedelta(seconds=1),
        )
        self.assertTrue(product.is_recipe_stale)

    def test_false_when_synced_after_update(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="SyncDet NR4",
            recipe=self.recipe,
            recipe_synced_at=self.recipe.updated_at + timedelta(seconds=1),
        )
        self.assertFalse(product.is_recipe_stale)


class ProductListAnnotationTest(TestCase):
    """Test that the Case/When annotation matches the property."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="SyncDet AnnRecept")

    def _annotated_qs(self) -> list[Product]:
        from django.db.models import BooleanField, Case, F, Value, When

        return list(
            Product.objects.annotate(
                _is_recipe_stale=Case(
                    When(recipe__isnull=True, then=Value(False)),
                    When(recipe_synced_at__isnull=True, recipe__isnull=False, then=Value(True)),
                    When(recipe_synced_at__lt=F("recipe__updated_at"), then=Value(True)),
                    default=Value(False),
                    output_field=BooleanField(),
                )
            )
        )

    def test_annotation_no_recipe(self) -> None:
        Product.objects.create(tenant=self.tenant, name="SyncDet Ann1", recipe=None)
        products = self._annotated_qs()
        p = next(p for p in products if p.name == "SyncDet Ann1")
        self.assertFalse(p._is_recipe_stale)  # type: ignore[attr-defined]

    def test_annotation_stale(self) -> None:
        Product.objects.create(
            tenant=self.tenant, name="SyncDet Ann2", recipe=self.recipe, recipe_synced_at=None
        )
        products = self._annotated_qs()
        p = next(p for p in products if p.name == "SyncDet Ann2")
        self.assertTrue(p._is_recipe_stale)  # type: ignore[attr-defined]

    def test_annotation_up_to_date(self) -> None:
        Product.objects.create(
            tenant=self.tenant,
            name="SyncDet Ann3",
            recipe=self.recipe,
            recipe_synced_at=self.recipe.updated_at + timedelta(seconds=1),
        )
        products = self._annotated_qs()
        p = next(p for p in products if p.name == "SyncDet Ann3")
        self.assertFalse(p._is_recipe_stale)  # type: ignore[attr-defined]
