"""Tests voor het copy_tenant_content management command.

Zie `docs/features/copy-tenant-content.md` voor scope en doel. Gebruikt
TwoTenantTestCase (source=self.tenant, target=self.other_tenant).
"""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction

from branding.models import BrandKit
from core.management.commands._copy_tenant_export import export_tenant_content
from core.management.commands._copy_tenant_import import import_tenant_content
from core.test_base import TwoTenantTestCase
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductOption,
    ProductPrice,
    VatCategory,
)
from recipes.models import (
    Ingredient,
    PreparationStep,
    Recipe,
    RecipeCategory,
    RecipeComposition,
    RecipeIngredient,
)
from site_settings.models import BakerySettings


class CopyTenantContentTests(TwoTenantTestCase):
    """Integration tests voor export + import flow."""

    def setUp(self) -> None:
        super().setUp()
        # Populate source tenant (self.tenant) met realistische content
        self.source_vat = VatCategory.objects.create(
            tenant=self.tenant,
            name="Laag BTW Eigen",
            slug="laag-eigen",
            rate=Decimal("0.0900"),
        )
        self.source_cat = ProductCategory.objects.create(
            tenant=self.tenant,
            name="Brood",
            slug="brood",
        )
        self.source_recipe_cat = RecipeCategory.objects.create(
            tenant=self.tenant,
            name="Zuurdesem",
        )
        self.source_ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Tarwebloem T65",
            cost_per_kg=Decimal("1.50"),
        )
        self.source_recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Basisdeeg Brood",
            category=self.source_recipe_cat,
            final_weight=Decimal("800"),
        )
        RecipeIngredient.objects.create(
            recipe=self.source_recipe,
            ingredient=self.source_ingredient,
            amount_grams=Decimal("500"),
            percentage=Decimal("100"),
            is_flour=True,
        )
        PreparationStep.objects.create(
            recipe=self.source_recipe,
            instruction="Meng bloem en water",
            duration_minutes=10,
        )
        self.source_price_cat_retail = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Retail Eigen",
            slug="retail-eigen",
        )
        self.source_price_cat_wholesale = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Wholesale Eigen",
            slug="wholesale-eigen",
            source_category=self.source_price_cat_retail,
            discount_percentage=Decimal("10"),
        )
        self.source_product = Product.objects.create(
            tenant=self.tenant,
            name="Spelt Volkoren",
            sku="SV-001",
            vat_category=self.source_vat,
            recipe=self.source_recipe,
            weight_grams=800,
        )
        self.source_product.categories.add(self.source_cat)
        ProductPrice.objects.create(
            product=self.source_product,
            category=self.source_price_cat_retail,
            price=Decimal("4.50"),
        )
        self.source_variant = Product.objects.create(
            tenant=self.tenant,
            name="Spelt Volkoren Half",
            sku="SV-001-H",
            parent=self.source_product,
            vat_category=self.source_vat,
        )
        ProductOption.objects.create(
            product=self.source_product,
            name="Gesneden",
        )
        BakerySettings.objects.update_or_create(
            tenant=self.tenant,
            defaults={"bakery_name": "Korenschoof Bakkerij", "city": "Heerlen"},
        )
        BrandKit.objects.update_or_create(
            tenant=self.tenant,
            defaults={"app_title": "Korenschoof", "tagline": "Dagvers brood"},
        )
        # ShowcaseCard niet aangemaakt in setUp omdat image+quote required zijn
        # en een dummy image + quote maakt de test onnodig complex. Happy path
        # test dekt ShowcaseCard lege lijst genoeg.

        # Source tenant settings die gekopieerd moeten worden
        self.tenant.order_prefix = "KRS"
        self.tenant.free_shipping_threshold = Decimal("35.00")
        self.tenant.minimum_order_amount = Decimal("10.00")
        self.tenant.company_name = "Bakkerij Korenschoof BV"
        self.tenant.legal_terms_content = "Onze eigen voorwaarden"
        self.tenant.save()

    def _export_and_import(self) -> None:
        data = export_tenant_content(self.tenant)
        import_tenant_content(data, self.other_tenant)

    def test_happy_path_imports_all_scope_models(self) -> None:
        self._export_and_import()

        # Simple models
        self.assertEqual(
            VatCategory.objects.filter(tenant=self.other_tenant, slug="laag-eigen").count(),
            1,
        )
        self.assertEqual(
            ProductCategory.objects.filter(tenant=self.other_tenant, slug="brood").count(),
            1,
        )
        self.assertEqual(
            Ingredient.objects.filter(tenant=self.other_tenant, name="Tarwebloem T65").count(),
            1,
        )
        self.assertEqual(
            RecipeCategory.objects.filter(tenant=self.other_tenant, name="Zuurdesem").count(),
            1,
        )

        # Product en variant
        parent = Product.objects.get(tenant=self.other_tenant, sku="SV-001")
        variant = Product.objects.get(tenant=self.other_tenant, sku="SV-001-H")
        self.assertEqual(variant.parent, parent)
        self.assertEqual(parent.categories.count(), 1)
        first_cat = parent.categories.first()
        assert first_cat is not None
        self.assertEqual(first_cat.slug, "brood")

        # ProductPrice
        self.assertEqual(ProductPrice.objects.filter(product=parent).count(), 1)

        # Recipe + koppeling vanuit product
        self.assertIsNotNone(parent.recipe)
        assert parent.recipe is not None
        self.assertEqual(parent.recipe.name, "Basisdeeg Brood")
        self.assertEqual(RecipeIngredient.objects.filter(recipe=parent.recipe).count(), 1)
        self.assertEqual(PreparationStep.objects.filter(recipe=parent.recipe).count(), 1)

        # Settings
        self.assertEqual(BakerySettings.objects.filter(tenant=self.other_tenant).count(), 1)
        self.assertEqual(BrandKit.objects.filter(tenant=self.other_tenant).count(), 1)

    def test_price_category_self_ref_remapped(self) -> None:
        self._export_and_import()

        retail = PriceCategory.objects.get(tenant=self.other_tenant, slug="retail-eigen")
        wholesale = PriceCategory.objects.get(tenant=self.other_tenant, slug="wholesale-eigen")
        self.assertEqual(wholesale.source_category, retail)
        self.assertEqual(wholesale.discount_percentage, Decimal("10"))

    def test_tenant_safe_fields_updated(self) -> None:
        original_slug = self.other_tenant.slug
        original_domain = self.other_tenant.domain
        self._export_and_import()

        self.other_tenant.refresh_from_db()
        self.assertEqual(self.other_tenant.order_prefix, "KRS")
        self.assertEqual(self.other_tenant.free_shipping_threshold, Decimal("35.00"))
        self.assertEqual(self.other_tenant.company_name, "Bakkerij Korenschoof BV")
        self.assertEqual(self.other_tenant.legal_terms_content, "Onze eigen voorwaarden")
        # Unsafe velden blijven ongewijzigd
        self.assertEqual(self.other_tenant.slug, original_slug)
        self.assertEqual(self.other_tenant.domain, original_domain)

    def test_mollie_api_key_not_exported(self) -> None:
        self.tenant.mollie_api_key = "test_live_secret_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        data = export_tenant_content(self.tenant)
        # mollie_api_key mag NIET in tenant_settings staan
        self.assertNotIn("mollie_api_key", data["tenant_settings"])
        # Ook niet elders in de data
        self.assertNotIn(
            "test_live_secret_key",
            str(data),
            "mollie_api_key waarde mag niet in geexporteerde JSON voorkomen",
        )

    def test_skip_on_conflict_existing_product(self) -> None:
        # Bestaand product op target met zelfde SKU
        existing_vat = VatCategory.objects.create(
            tenant=self.other_tenant,
            name="Target Laag",
            slug="target-laag",
            rate=Decimal("0.0900"),
        )
        existing = Product.objects.create(
            tenant=self.other_tenant,
            name="Bestaand Spelt",
            sku="SV-001",
            vat_category=existing_vat,
        )

        data = export_tenant_content(self.tenant)
        report = import_tenant_content(data, self.other_tenant)

        # Product moet precies 1 zijn (de bestaande, niet dubbel)
        products = Product.objects.filter(tenant=self.other_tenant, sku="SV-001")
        self.assertEqual(products.count(), 1)
        first_product = products.first()
        assert first_product is not None
        self.assertEqual(first_product.pk, existing.pk)
        # Naam blijft ongewijzigd
        existing.refresh_from_db()
        self.assertEqual(existing.name, "Bestaand Spelt")
        # Report telt minstens 1 skipped
        self.assertGreaterEqual(report.skipped.get("Product", 0), 1)

    def test_bakery_settings_overwrite_on_target(self) -> None:
        # Bestaande BakerySettings op target
        existing, _ = BakerySettings.objects.update_or_create(
            tenant=self.other_tenant,
            defaults={"bakery_name": "Oude naam", "city": "Amsterdam"},
        )
        self._export_and_import()

        # Zelfde PK (get_or_create vond het bestaande record) maar nieuwe waarden
        existing.refresh_from_db()
        self.assertEqual(existing.bakery_name, "Korenschoof Bakkerij")
        self.assertEqual(existing.city, "Heerlen")

    def test_brand_kit_overwrite_on_target(self) -> None:
        existing, _ = BrandKit.objects.update_or_create(
            tenant=self.other_tenant,
            defaults={"app_title": "Oude title", "tagline": "Oude tagline"},
        )
        self._export_and_import()

        existing.refresh_from_db()
        self.assertEqual(existing.app_title, "Korenschoof")
        self.assertEqual(existing.tagline, "Dagvers brood")

    def test_product_recipe_missing_fk_becomes_null(self) -> None:
        """Als product een recipe FK heeft naar recept dat buiten scope valt, wordt het NULL + warning."""
        data = export_tenant_content(self.tenant)
        # Verwijder het recept uit de export, product verwijst dan naar onbekend
        data["recipes"] = []
        data["recipe_ingredients"] = []
        data["recipe_compositions"] = []
        data["preparation_steps"] = []

        report = import_tenant_content(data, self.other_tenant)

        parent = Product.objects.get(tenant=self.other_tenant, sku="SV-001")
        self.assertIsNone(parent.recipe)
        # Warning in rapport
        self.assertTrue(
            any("recipe" in w.lower() for w in report.warnings),
            f"Verwachtte recipe warning, got: {report.warnings}",
        )

    def test_variant_parent_remapping(self) -> None:
        """Variants krijgen hun parent_id correct geremapped naar target tenant."""
        self._export_and_import()

        variant = Product.objects.get(tenant=self.other_tenant, sku="SV-001-H")
        self.assertIsNotNone(variant.parent)
        assert variant.parent is not None
        self.assertEqual(variant.parent.sku, "SV-001")
        # Parent ligt op target tenant, niet source
        self.assertEqual(variant.parent.tenant, self.other_tenant)

    def test_image_paths_collected(self) -> None:
        """image_paths sectie bevat een (lege bij afwezige images) lijst."""
        data = export_tenant_content(self.tenant)
        self.assertIn("image_paths", data)
        self.assertIsInstance(data["image_paths"], list)

    def test_idempotent_second_run_all_skips(self) -> None:
        """Twee keer runnen is veilig: tweede keer alleen skips."""
        self._export_and_import()
        data = export_tenant_content(self.tenant)
        report = import_tenant_content(data, self.other_tenant)

        # Tweede run mag voor producten alleen skips zien
        self.assertEqual(report.imported.get("Product", 0), 0)
        self.assertGreaterEqual(report.skipped.get("Product", 0), 2)  # parent + variant

    def test_dry_run_does_not_persist(self) -> None:
        """Dry-run via savepoint rollback laat geen wijzigingen achter."""
        with transaction.atomic():
            data = export_tenant_content(self.tenant)
            import_tenant_content(data, self.other_tenant)
            transaction.set_rollback(True)

        # Niks op target
        self.assertEqual(Product.objects.filter(tenant=self.other_tenant).count(), 0)
        self.assertEqual(Recipe.objects.filter(tenant=self.other_tenant).count(), 0)
        self.assertEqual(Ingredient.objects.filter(tenant=self.other_tenant).count(), 0)

    def test_nested_recipe_composition_imported(self) -> None:
        """RecipeComposition met parent en child recepten wordt correct geimporteerd."""
        child_recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Voordeeg",
        )
        RecipeComposition.objects.create(
            parent_recipe=self.source_recipe,
            child_recipe=child_recipe,
            percentage=Decimal("20"),
        )

        self._export_and_import()

        parent_on_target = Recipe.objects.get(tenant=self.other_tenant, name="Basisdeeg Brood")
        child_on_target = Recipe.objects.get(tenant=self.other_tenant, name="Voordeeg")
        composition = RecipeComposition.objects.filter(
            parent_recipe=parent_on_target, child_recipe=child_on_target
        )
        self.assertEqual(composition.count(), 1)
        first_comp = composition.first()
        assert first_comp is not None
        self.assertEqual(first_comp.percentage, Decimal("20"))
