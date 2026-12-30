"""Smoke tests for products data migrations (price conversion, webshop_order seed)."""

from __future__ import annotations

import importlib
from decimal import Decimal

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductCategoryOrder,
    ProductOption,
    ProductPrice,
    VatCategory,
)

_migration = importlib.import_module("products.migrations.0036_convert_prices_to_excl")
_seed_migration = importlib.import_module("products.migrations.0051_product_webshop_order")
_pco_migration = importlib.import_module("products.migrations.0052_product_category_order")


class ConvertPricesToExclTests(MadeFlowTestCase):
    """Test forward + reverse of 0036_convert_prices_to_excl migration logic."""

    def setUp(self) -> None:
        super().setUp()
        # retail = display_incl_vat=True (default from base)
        self.retail = self.price_category
        self.retail.display_incl_vat = True
        self.retail.save(update_fields=["display_incl_vat"])

        self.b2b = PriceCategory.objects.create(
            tenant=self.tenant,
            name="B2B",
            slug="b2b",
            display_incl_vat=False,
        )

        self.vat_hoog, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.21")},
        )

    def _run_forward(self) -> None:
        """Run the forward migration function directly."""
        from django.apps import apps

        _migration.convert_prices_to_excl(apps, None)

    def _run_reverse(self) -> None:
        """Run the reverse migration function directly."""
        from django.apps import apps

        _migration.convert_prices_to_incl(apps, None)

    def test_product_a_retail_9pct(self) -> None:
        """Product A: retail EUR 10.00 incl 9% BTW -> EUR 9.17 excl."""
        product = Product.objects.create(
            tenant=self.tenant, name="Product A", vat_category=self.vat_laag
        )
        pp = ProductPrice.objects.create(
            product=product, category=self.retail, price=Decimal("10.00")
        )
        self._run_forward()
        pp.refresh_from_db()
        self.assertEqual(pp.price, Decimal("9.17"))

    def test_product_b_retail_9pct(self) -> None:
        """Product B: retail EUR 5.50 incl 9% BTW -> EUR 5.05 excl."""
        product = Product.objects.create(
            tenant=self.tenant, name="Product B", vat_category=self.vat_laag
        )
        pp = ProductPrice.objects.create(
            product=product, category=self.retail, price=Decimal("5.50")
        )
        self._run_forward()
        pp.refresh_from_db()
        self.assertEqual(pp.price, Decimal("5.05"))

    def test_product_c_retail_21pct(self) -> None:
        """Product C: retail EUR 12.10 incl 21% BTW -> EUR 10.00 excl."""
        product = Product.objects.create(
            tenant=self.tenant, name="Product C", vat_category=self.vat_hoog
        )
        pp = ProductPrice.objects.create(
            product=product, category=self.retail, price=Decimal("12.10")
        )
        self._run_forward()
        pp.refresh_from_db()
        self.assertEqual(pp.price, Decimal("10.00"))

    def test_product_d_b2b_unchanged(self) -> None:
        """Product D: B2B EUR 8.00 excl (display_incl_vat=False) -> unchanged."""
        product = Product.objects.create(
            tenant=self.tenant, name="Product D", vat_category=self.vat_laag
        )
        pp = ProductPrice.objects.create(product=product, category=self.b2b, price=Decimal("8.00"))
        self._run_forward()
        pp.refresh_from_db()
        self.assertEqual(pp.price, Decimal("8.00"))

    def test_product_e_no_vat_unchanged(self) -> None:
        """Product E: no vat_category -> unchanged, warning logged."""
        product = Product.objects.create(tenant=self.tenant, name="Product E", vat_category=None)
        pp = ProductPrice.objects.create(
            product=product, category=self.retail, price=Decimal("7.00")
        )
        with self.assertLogs("products.migrations.0036_convert_prices_to_excl", level="WARNING"):
            self._run_forward()
        pp.refresh_from_db()
        self.assertEqual(pp.price, Decimal("7.00"))

    def test_option_adjustment_converted(self) -> None:
        """Option with adjustment EUR 0.50 incl 9% -> EUR 0.46 excl."""
        product = Product.objects.create(
            tenant=self.tenant, name="Product F", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("10.00"))
        opt = ProductOption.objects.create(
            product=product, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        self._run_forward()
        opt.refresh_from_db()
        self.assertEqual(opt.price_adjustment, Decimal("0.46"))

    def test_option_no_vat_unchanged(self) -> None:
        """Option on product without vat_category -> unchanged."""
        product = Product.objects.create(tenant=self.tenant, name="Product G", vat_category=None)
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("5.00"))
        opt = ProductOption.objects.create(
            product=product, name="Verpakt", price_adjustment=Decimal("1.00")
        )
        # Suppress the expected warning from the ProductPrice conversion
        with self.assertLogs("products.migrations.0036_convert_prices_to_excl", level="WARNING"):
            self._run_forward()
        opt.refresh_from_db()
        self.assertEqual(opt.price_adjustment, Decimal("1.00"))

    def test_reverse_restores_incl(self) -> None:
        """Forward then reverse returns to original value."""
        product = Product.objects.create(
            tenant=self.tenant, name="Round-trip", vat_category=self.vat_laag
        )
        pp = ProductPrice.objects.create(
            product=product, category=self.retail, price=Decimal("10.00")
        )
        self._run_forward()
        pp.refresh_from_db()
        self.assertEqual(pp.price, Decimal("9.17"))
        self._run_reverse()
        pp.refresh_from_db()
        self.assertEqual(pp.price, Decimal("10.00"))

    def test_reverse_option_restores_incl(self) -> None:
        """Forward then reverse on option returns to original value."""
        product = Product.objects.create(
            tenant=self.tenant, name="Round-trip Opt", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("10.00"))
        opt = ProductOption.objects.create(
            product=product, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        self._run_forward()
        opt.refresh_from_db()
        self.assertEqual(opt.price_adjustment, Decimal("0.46"))
        self._run_reverse()
        opt.refresh_from_db()
        self.assertEqual(opt.price_adjustment, Decimal("0.50"))


class SeedWebshopOrderTests(TwoTenantTestCase):
    """Test the webshop_order seed in 0051_product_webshop_order."""

    def _seed(self) -> None:
        """Run the forward seed function directly against the real apps registry."""
        from django.apps import apps

        _seed_migration.seed_webshop_order(apps, None)

    def test_distinct_ascending_by_name(self) -> None:
        """Top-level products get distinct, name-ordered webshop_order values."""
        croissant = Product.objects.create(tenant=self.tenant, name="Croissant")
        appeltaart = Product.objects.create(tenant=self.tenant, name="Appeltaart")
        brood = Product.objects.create(tenant=self.tenant, name="Brood")
        self._seed()
        for product in (appeltaart, brood, croissant):
            product.refresh_from_db()
        self.assertEqual(appeltaart.webshop_order, 0)
        self.assertEqual(brood.webshop_order, 1)
        self.assertEqual(croissant.webshop_order, 2)
        orders = {appeltaart.webshop_order, brood.webshop_order, croissant.webshop_order}
        self.assertEqual(len(orders), 3)

    def test_variants_stay_zero(self) -> None:
        """A variant (parent set) is not seeded and keeps webshop_order 0."""
        parent = Product.objects.create(tenant=self.tenant, name="Brood")
        variant = Product.objects.create(tenant=self.tenant, name="Brood gesneden", parent=parent)
        self._seed()
        variant.refresh_from_db()
        self.assertEqual(variant.webshop_order, 0)

    def test_tenant_isolation(self) -> None:
        """Each tenant is numbered independently; the two do not cross."""
        appel_a = Product.objects.create(tenant=self.tenant, name="Appel")
        banaan_a = Product.objects.create(tenant=self.tenant, name="Banaan")
        appel_b = Product.objects.create(tenant=self.other_tenant, name="Appel")
        banaan_b = Product.objects.create(tenant=self.other_tenant, name="Banaan")
        self._seed()
        for product in (appel_a, banaan_a, appel_b, banaan_b):
            product.refresh_from_db()
        self.assertEqual((appel_a.webshop_order, banaan_a.webshop_order), (0, 1))
        self.assertEqual((appel_b.webshop_order, banaan_b.webshop_order), (0, 1))

    def test_idempotent(self) -> None:
        """Running the seed twice yields the same order."""
        appel = Product.objects.create(tenant=self.tenant, name="Appel")
        banaan = Product.objects.create(tenant=self.tenant, name="Banaan")
        self._seed()
        self._seed()
        appel.refresh_from_db()
        banaan.refresh_from_db()
        self.assertEqual(appel.webshop_order, 0)
        self.assertEqual(banaan.webshop_order, 1)

    def test_empty_tenant_no_error(self) -> None:
        """A tenant without top-level products is skipped without error."""
        Product.objects.create(tenant=self.tenant, name="Appel")
        self._seed()  # other_tenant has no products; must not raise
        self.assertFalse(Product.objects.filter(tenant=self.other_tenant).exists())


class SeedProductCategoryOrderTests(TwoTenantTestCase):
    """Test the ProductCategoryOrder seed in 0052_product_category_order."""

    def _seed(self) -> None:
        """Run the forward seed function directly against the real apps registry."""
        from django.apps import apps

        _pco_migration.seed_product_category_order(apps, None)

    def _category(self, tenant: Tenant, name: str, slug: str) -> ProductCategory:
        return ProductCategory.objects.create(tenant=tenant, name=name, slug=slug)

    def test_one_row_per_pair_with_webshop_order(self) -> None:
        """Each (top-level product, category) pair gets a PCO row seeded to webshop_order."""
        taarten = self._category(self.tenant, "Taarten", "taarten")
        brood = self._category(self.tenant, "Brood", "brood")
        appeltaart = Product.objects.create(tenant=self.tenant, name="Appeltaart", webshop_order=3)
        appeltaart.categories.add(taarten, brood)
        stokbrood = Product.objects.create(tenant=self.tenant, name="Stokbrood", webshop_order=7)
        stokbrood.categories.add(brood)

        self._seed()

        self.assertEqual(ProductCategoryOrder.objects.count(), 3)
        self.assertEqual(
            ProductCategoryOrder.objects.get(product=appeltaart, category=taarten).order, 3
        )
        self.assertEqual(
            ProductCategoryOrder.objects.get(product=appeltaart, category=brood).order, 3
        )
        self.assertEqual(
            ProductCategoryOrder.objects.get(product=stokbrood, category=brood).order, 7
        )

    def test_variant_gets_no_row(self) -> None:
        """A variant (parent set) is not seeded even if it shares the M2M."""
        brood = self._category(self.tenant, "Brood", "brood")
        parent = Product.objects.create(tenant=self.tenant, name="Brood", webshop_order=1)
        parent.categories.add(brood)
        variant = Product.objects.create(
            tenant=self.tenant, name="Brood gesneden", parent=parent, webshop_order=2
        )
        variant.categories.add(brood)

        self._seed()

        self.assertEqual(ProductCategoryOrder.objects.count(), 1)
        self.assertFalse(ProductCategoryOrder.objects.filter(product=variant).exists())

    def test_product_without_categories_no_row(self) -> None:
        """A top-level product in no category gets no PCO row."""
        Product.objects.create(tenant=self.tenant, name="Los product", webshop_order=0)
        self._seed()
        self.assertEqual(ProductCategoryOrder.objects.count(), 0)

    def test_tenant_isolation(self) -> None:
        """Seeded rows carry the product's own tenant; tenants do not cross."""
        cat_a = self._category(self.tenant, "Taarten", "taarten")
        cat_b = self._category(self.other_tenant, "Taarten", "taarten")
        prod_a = Product.objects.create(tenant=self.tenant, name="Taart A", webshop_order=0)
        prod_a.categories.add(cat_a)
        prod_b = Product.objects.create(tenant=self.other_tenant, name="Taart B", webshop_order=0)
        prod_b.categories.add(cat_b)

        self._seed()

        self.assertEqual(ProductCategoryOrder.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(ProductCategoryOrder.objects.for_tenant(self.other_tenant).count(), 1)
        self.assertEqual(ProductCategoryOrder.objects.get(product=prod_a).tenant_id, self.tenant.id)

    def test_idempotent(self) -> None:
        """Running the seed twice yields no duplicate rows."""
        taarten = self._category(self.tenant, "Taarten", "taarten")
        appeltaart = Product.objects.create(tenant=self.tenant, name="Appeltaart", webshop_order=5)
        appeltaart.categories.add(taarten)

        self._seed()
        self._seed()

        self.assertEqual(ProductCategoryOrder.objects.count(), 1)
        self.assertEqual(
            ProductCategoryOrder.objects.get(product=appeltaart, category=taarten).order, 5
        )

    def test_empty_tenant_no_error(self) -> None:
        """No products at all: seed creates no rows and does not raise."""
        self._seed()
        self.assertEqual(ProductCategoryOrder.objects.count(), 0)

    def test_related_names(self) -> None:
        """Both related_names resolve to the seeded rows."""
        taarten = self._category(self.tenant, "Taarten", "taarten")
        appeltaart = Product.objects.create(tenant=self.tenant, name="Appeltaart", webshop_order=0)
        appeltaart.categories.add(taarten)
        self._seed()
        self.assertEqual(appeltaart.category_orders.count(), 1)
        self.assertEqual(taarten.product_orders.count(), 1)

    def test_query_budget_constant_in_pairs(self) -> None:
        """The seed query count is bounded and does not grow with the pair count.

        Vangnet tegen een toekomstige refactor naar per-rij-INSERT: vier producten
        in twee categorieën (acht koppelingen) blijven binnen een vast budget van
        twee lees-queries + één gebatchte INSERT.
        """
        taarten = self._category(self.tenant, "Taarten", "taarten")
        brood = self._category(self.tenant, "Brood", "brood")
        for index in range(4):
            product = Product.objects.create(
                tenant=self.tenant, name=f"Product {index}", webshop_order=index
            )
            product.categories.add(taarten, brood)

        with self.assertNumQueries(3):
            self._seed()

        self.assertEqual(ProductCategoryOrder.objects.count(), 8)
