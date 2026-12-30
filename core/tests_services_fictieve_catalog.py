"""De eigen voorbeeldcatalogus gebruikt samenhangende, tenantgebonden gegevens."""

from __future__ import annotations

from decimal import Decimal

from core.models import Tenant
from core.services._fictieve_demo_catalog import _seed_catalog
from core.test_base import TwoTenantTestCase
from products.models import Product, ProductPrice
from recipes.models import Ingredient, Recipe
from recipes.tests.stuk_van_het_recept import per_stuk


class FictieveCatalogTests(TwoTenantTestCase):
    def test_catalog_has_own_recipes_prices_and_no_other_tenant_changes(self) -> None:
        demo = Tenant.objects.create(name="Lege demo", slug="lege-demo", is_demo=True)
        other_before = list(self.other_tenant.price_categories.values())
        catalog = _seed_catalog(demo)
        self.assertEqual(len(catalog.products), 3)
        self.assertEqual(Product.objects.filter(tenant=demo).count(), 3)
        self.assertEqual(ProductPrice.objects.filter(product__tenant=demo).count(), 6)
        self.assertEqual(Recipe.objects.filter(tenant=demo).count(), 3)
        self.assertEqual(Ingredient.objects.filter(tenant=demo).count(), 4)
        self.assertEqual(catalog.retail.allowed_payment_methods, ["cod", "mollie"])
        self.assertEqual(catalog.business.allowed_payment_methods, ["on_account"])
        for product in catalog.products:
            self.assertTrue(product.name.startswith("Voorbeeld"))
            self.assertEqual(product.tenant_id, demo.pk)
            recipe = product.recipe
            assert recipe is not None
            self.assertEqual(recipe.tenant_id, demo.pk)
            self.assertEqual(recipe.input_mode, "pct")
            self.assertEqual(recipe.recipe_ingredients.count(), 4)
            self.assertEqual(
                recipe.recipe_ingredients.get(is_flour=True).percentage, Decimal("100")
            )
            self.assertEqual(product.recipe_synced_at, recipe.updated_at)
            self.assertEqual(product.allergens, ["gluten"])
            self.assertFalse(product.biologisch)
        self.assertEqual(list(self.other_tenant.price_categories.values()), other_before)
        self.assertFalse(Product.objects.filter(tenant=self.other_tenant).exists())

    def test_example_recipe_calculates_without_imported_nutrition(self) -> None:
        demo = Tenant.objects.create(name="Rekendemo", slug="rekendemo", is_demo=True)
        catalog = _seed_catalog(demo)
        recipe = catalog.products[0].recipe
        assert recipe is not None
        result = per_stuk(recipe, quantity=10)
        self.assertEqual(result.expected_yield, Decimal("8000"))
        self.assertEqual(result.total_hydration, Decimal("65"))
        self.assertEqual(len(result.totals_per_ingredient), 4)
        self.assertTrue(all(ingredient.energy_kj is None for ingredient in demo.ingredients.all()))
