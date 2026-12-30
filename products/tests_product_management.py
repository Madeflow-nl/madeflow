"""Tests for product management model extensions (Commit 1)."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Tenant
from products.models import (
    PriceCategory,
    Product,
    ProductChangeLog,
    ProductOption,
    ProductPrice,
)


class ProductSkuAutoGenerationTest(TestCase):
    """Test SKU auto-generation."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_sku_auto_generation(self) -> None:
        """Product without SKU gets auto-generated SKU."""
        product = Product.objects.create(name="Brood A", tenant=self.tenant)
        self.assertEqual(product.sku, "SKU-0001")

    def test_sku_auto_generation_sequence(self) -> None:
        """Sequential products get incrementing SKUs."""
        p1 = Product.objects.create(name="Brood A", tenant=self.tenant)
        p2 = Product.objects.create(name="Brood B", tenant=self.tenant)
        self.assertEqual(p1.sku, "SKU-0001")
        self.assertEqual(p2.sku, "SKU-0002")

    def test_sku_not_overwritten_if_provided(self) -> None:
        """Provided SKU is preserved."""
        product = Product.objects.create(name="Custom SKU", sku="CUSTOM-001", tenant=self.tenant)
        self.assertEqual(product.sku, "CUSTOM-001")


class ProductArchiveTest(TestCase):
    """Test archive/restore functionality."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_archive_product(self) -> None:
        """Archiving sets is_archived=True and is_active=False."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        product.archive()
        product.refresh_from_db()
        self.assertTrue(product.is_archived)
        self.assertFalse(product.is_active)

    def test_archive_cascades_to_variants(self) -> None:
        """Archiving parent archives all children."""
        parent = Product.objects.create(name="Zuurdesem", sku="ZD-001", tenant=self.tenant)
        child1 = Product.objects.create(
            name="Zuurdesem Heel", sku="ZD-002", parent=parent, tenant=self.tenant
        )
        child2 = Product.objects.create(
            name="Zuurdesem Half", sku="ZD-003", parent=parent, tenant=self.tenant
        )
        parent.archive()
        child1.refresh_from_db()
        child2.refresh_from_db()
        self.assertTrue(child1.is_archived)
        self.assertFalse(child1.is_active)
        self.assertTrue(child2.is_archived)
        self.assertFalse(child2.is_active)

    def test_restore_product(self) -> None:
        """Restoring sets is_archived=False."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        product.archive()
        product.restore()
        product.refresh_from_db()
        self.assertFalse(product.is_archived)

    def test_is_archived_default_false(self) -> None:
        """New product has is_archived=False."""
        product = Product.objects.create(name="Nieuw", tenant=self.tenant)
        self.assertFalse(product.is_archived)


class ProductVariantTest(TestCase):
    """Test parent-child variant relations."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_parent_child_relation(self) -> None:
        """Child product references parent."""
        parent = Product.objects.create(name="Zuurdesem", sku="ZD-001", tenant=self.tenant)
        child = Product.objects.create(
            name="Zuurdesem Heel",
            sku="ZD-002",
            parent=parent,
            variant_name="Heel",
            tenant=self.tenant,
        )
        self.assertEqual(child.parent, parent)
        self.assertIn(child, parent.variants.all())

    def test_max_one_level_deep(self) -> None:
        """Variant of a variant raises ValidationError."""
        grandparent = Product.objects.create(name="Parent", sku="P-001", tenant=self.tenant)
        parent = Product.objects.create(
            name="Child", sku="C-001", parent=grandparent, tenant=self.tenant
        )
        grandchild = Product(name="Grandchild", sku="GC-001", parent=parent, tenant=self.tenant)
        with self.assertRaises(ValidationError):
            grandchild.full_clean()

    def test_parents_only_queryset(self) -> None:
        """parents_only() excludes child products."""
        parent = Product.objects.create(name="Parent", sku="P-001", tenant=self.tenant)
        Product.objects.create(name="Child", sku="C-001", parent=parent, tenant=self.tenant)
        parents = Product.objects.parents_only()
        self.assertEqual(parents.count(), 1)
        self.assertEqual(parents.first(), parent)


class ProductQuerySetTest(TestCase):
    """Test custom queryset methods."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_active_queryset_excludes_archived(self) -> None:
        """active() excludes archived products."""
        Product.objects.create(name="Active", sku="A-001", tenant=self.tenant)
        archived = Product.objects.create(name="Archived", sku="A-002", tenant=self.tenant)
        archived.archive()
        active = Product.objects.active()
        self.assertEqual(active.count(), 1)
        self.assertEqual(active.first().name, "Active")  # type: ignore[union-attr]

    def test_inactive_queryset(self) -> None:
        """inactive() returns only inactive non-archived products."""
        Product.objects.create(name="Active", sku="A-001", tenant=self.tenant)
        inactive = Product.objects.create(
            name="Inactive", sku="I-001", is_active=False, tenant=self.tenant
        )
        result = Product.objects.inactive()
        self.assertEqual(result.count(), 1)
        self.assertEqual(result.first(), inactive)

    def test_archived_queryset(self) -> None:
        """archived() returns only archived products."""
        Product.objects.create(name="Active", sku="A-001", tenant=self.tenant)
        to_archive = Product.objects.create(name="To Archive", sku="AR-001", tenant=self.tenant)
        to_archive.archive()
        result = Product.objects.archived()
        self.assertEqual(result.count(), 1)
        self.assertEqual(result.first(), to_archive)


class ProductRecipeFkTest(TestCase):
    """Test recipe foreign key."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_recipe_fk_nullable(self) -> None:
        """Product can be created without recipe."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        self.assertIsNone(product.recipe)

    def test_recipe_fk_set(self) -> None:
        """Product can link to a recipe."""
        tenant = self.tenant
        from recipes.models import Recipe

        recipe = Recipe.objects.create(name="Zuurdesem recept", tenant=tenant)
        product = Product.objects.create(
            name="Zuurdesem", sku="ZD-001", recipe=recipe, tenant=self.tenant
        )
        product.refresh_from_db()
        self.assertEqual(product.recipe, recipe)

    def test_recipe_delete_sets_null(self) -> None:
        """Deleting recipe sets product.recipe to NULL."""
        tenant = self.tenant
        from recipes.models import Recipe

        recipe = Recipe.objects.create(name="Temp recept", tenant=tenant)
        product = Product.objects.create(
            name="Brood", sku="B-001", recipe=recipe, tenant=self.tenant
        )
        recipe.delete()
        product.refresh_from_db()
        self.assertIsNone(product.recipe)


class ProductPriceIsAvailableTest(TestCase):
    """Test ProductPrice.is_available."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.product = Product.objects.create(name="Test Brood", tenant=self.tenant)
        self.category = PriceCategory.objects.get(slug="retail")

    def test_is_available_default_true(self) -> None:
        """New ProductPrice has is_available=True."""
        price = ProductPrice.objects.create(
            product=self.product, category=self.category, price=Decimal("3.50")
        )
        self.assertTrue(price.is_available)

    def test_is_available_can_be_false(self) -> None:
        """ProductPrice can be created with is_available=False."""
        price = ProductPrice.objects.create(
            product=self.product,
            category=self.category,
            price=Decimal("3.50"),
            is_available=False,
        )
        price.refresh_from_db()
        self.assertFalse(price.is_available)


class ProductOptionTest(TestCase):
    """Test ProductOption model."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.product = Product.objects.create(name="Zuurdesem", sku="ZD-001", tenant=self.tenant)

    def test_option_creation(self) -> None:
        """Option with name and price_adjustment."""
        option = ProductOption.objects.create(
            product=self.product,
            name="Gesneden",
            price_adjustment=Decimal("0.50"),
        )
        self.assertEqual(option.name, "Gesneden")
        self.assertEqual(option.price_adjustment, Decimal("0.50"))

    def test_option_default_price_zero(self) -> None:
        """Default price_adjustment is 0."""
        option = ProductOption.objects.create(
            product=self.product,
            name="Gratis optie",
        )
        self.assertEqual(option.price_adjustment, Decimal("0.00"))

    def test_option_ordering(self) -> None:
        """Options ordered by display_order, then name."""
        ProductOption.objects.create(product=self.product, name="B-optie", display_order=2)
        ProductOption.objects.create(product=self.product, name="A-optie", display_order=1)
        ProductOption.objects.create(product=self.product, name="C-optie", display_order=1)
        options = list(self.product.options.values_list("name", flat=True))
        self.assertEqual(options, ["A-optie", "C-optie", "B-optie"])

    def test_option_str(self) -> None:
        """__str__ shows name and price adjustment."""
        option = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        self.assertEqual(str(option), "Gesneden (+€0.50)")

    def test_option_str_no_price(self) -> None:
        """__str__ without price adjustment."""
        option = ProductOption.objects.create(product=self.product, name="Gratis")
        self.assertEqual(str(option), "Gratis")

    def test_option_cascade_delete(self) -> None:
        """Deleting product cascades to options."""
        ProductOption.objects.create(product=self.product, name="Gesneden")
        self.assertEqual(ProductOption.objects.count(), 1)
        self.product.delete()
        self.assertEqual(ProductOption.objects.count(), 0)


class ProductChangeLogTest(TestCase):
    """Test audit trail."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.product = Product.objects.create(name="Test", sku="T-001", tenant=self.tenant)

    def test_changelog_creation(self) -> None:
        """ChangeLog entry stores action and changes."""
        log = ProductChangeLog.objects.create(
            product=self.product,
            action="created",
            changes={"name": {"old": "", "new": "Test"}},
        )
        self.assertEqual(log.action, "created")
        self.assertEqual(log.changes["name"]["new"], "Test")

    def test_changelog_ordering(self) -> None:
        """Newest entries first."""
        log1 = ProductChangeLog.objects.create(product=self.product, action="created")
        log2 = ProductChangeLog.objects.create(product=self.product, action="updated")
        logs = list(ProductChangeLog.objects.all())
        self.assertEqual(logs[0], log2)
        self.assertEqual(logs[1], log1)

    def test_changelog_cascade_delete(self) -> None:
        """Deleting product cascades to changelog."""
        ProductChangeLog.objects.create(product=self.product, action="created")
        self.assertEqual(ProductChangeLog.objects.count(), 1)
        self.product.delete()
        self.assertEqual(ProductChangeLog.objects.count(), 0)

    def test_changelog_str(self) -> None:
        """__str__ representation."""
        log = ProductChangeLog.objects.create(product=self.product, action="created")
        self.assertIn("Test", str(log))
        self.assertIn("created", str(log))
