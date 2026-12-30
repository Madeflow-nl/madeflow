"""Tests voor de product-sort service (per-categorie PCO + fail-closed)."""

from __future__ import annotations

from core.test_base import TwoTenantTestCase
from products.models import Product, ProductCategory, ProductCategoryOrder
from products.services import (
    ProductReorderError,
    reorder_products_global,
    reorder_products_in_category,
)


class ReorderProductsInCategoryTests(TwoTenantTestCase):
    """reorder_products_in_category: schrijft per-categorie naar ProductCategoryOrder."""

    def setUp(self) -> None:
        super().setUp()
        self.category = ProductCategory.objects.create(tenant=self.tenant, name="Brood")
        self.other_category = ProductCategory.objects.create(tenant=self.tenant, name="Gebak")
        self.p_a = self._product("Appel", 2, self.category)
        self.p_b = self._product("Banaan", 5, self.category)
        self.p_c = self._product("Citroen", 9, self.category)

    def _product(self, name: str, order: int, category: ProductCategory) -> Product:
        product = Product.objects.create(tenant=self.tenant, name=name, webshop_order=order)
        product.categories.add(category)
        return product

    def _pco_orders(self, category: ProductCategory) -> dict[int, int]:
        """Mapping product_id -> order voor een categorie."""
        return dict(
            ProductCategoryOrder.objects.filter(category=category).values_list(
                "product_id", "order"
            )
        )

    def test_writes_sequential_pco_order(self) -> None:
        """De nieuwe volgorde wordt als 0, 1, 2 in ProductCategoryOrder vastgelegd."""
        reorder_products_in_category(
            self.tenant, self.category, [self.p_c.pk, self.p_a.pk, self.p_b.pk]
        )
        self.assertEqual(
            self._pco_orders(self.category),
            {self.p_c.pk: 0, self.p_a.pk: 1, self.p_b.pk: 2},
        )

    def test_webshop_order_unchanged(self) -> None:
        """Een per-categorie sort raakt Product.webshop_order NIET."""
        reorder_products_in_category(
            self.tenant, self.category, [self.p_c.pk, self.p_a.pk, self.p_b.pk]
        )
        self.p_a.refresh_from_db()
        self.p_b.refresh_from_db()
        self.p_c.refresh_from_db()
        self.assertEqual(self.p_a.webshop_order, 2)
        self.assertEqual(self.p_b.webshop_order, 5)
        self.assertEqual(self.p_c.webshop_order, 9)

    def test_independent_order_per_category(self) -> None:
        """Een product in twee categorieen heeft per categorie een eigen order."""
        self.p_a.categories.add(self.other_category)
        self.p_d = self._product("Donut", 4, self.other_category)
        # Sorteer Brood: p_a achteraan. Sorteer Gebak: p_a vooraan.
        reorder_products_in_category(
            self.tenant, self.category, [self.p_b.pk, self.p_c.pk, self.p_a.pk]
        )
        reorder_products_in_category(self.tenant, self.other_category, [self.p_a.pk, self.p_d.pk])
        self.assertEqual(self._pco_orders(self.category)[self.p_a.pk], 2)
        self.assertEqual(self._pco_orders(self.other_category)[self.p_a.pk], 0)

    def test_lazy_creates_missing_row(self) -> None:
        """Een product zonder PCO-rij krijgt er een bij de eerste sort."""
        self.assertFalse(
            ProductCategoryOrder.objects.filter(product=self.p_a, category=self.category).exists()
        )
        reorder_products_in_category(
            self.tenant, self.category, [self.p_a.pk, self.p_b.pk, self.p_c.pk]
        )
        self.assertTrue(
            ProductCategoryOrder.objects.filter(product=self.p_a, category=self.category).exists()
        )

    def test_idempotent_on_unchanged_order(self) -> None:
        """Twee keer dezelfde volgorde toepassen levert geen dubbele rijen."""
        for _ in range(2):
            reorder_products_in_category(
                self.tenant, self.category, [self.p_a.pk, self.p_b.pk, self.p_c.pk]
            )
        self.assertEqual(ProductCategoryOrder.objects.filter(category=self.category).count(), 3)
        self.assertEqual(
            self._pco_orders(self.category),
            {self.p_a.pk: 0, self.p_b.pk: 1, self.p_c.pk: 2},
        )

    def test_foreign_tenant_id_raises(self) -> None:
        """Een product-ID van een andere tenant faalt fail-closed, geen rijen."""
        foreign = Product.objects.create(tenant=self.other_tenant, name="Extern", webshop_order=0)
        with self.assertRaises(ProductReorderError):
            reorder_products_in_category(self.tenant, self.category, [self.p_a.pk, foreign.pk])
        self.assertEqual(ProductCategoryOrder.objects.count(), 0)

    def test_id_outside_category_raises(self) -> None:
        """Een product dat niet in de categorie zit faalt fail-closed."""
        outsider = self._product("Eclair", 1, self.other_category)
        with self.assertRaises(ProductReorderError):
            reorder_products_in_category(self.tenant, self.category, [self.p_a.pk, outsider.pk])
        self.assertEqual(ProductCategoryOrder.objects.count(), 0)


class ReorderProductsGlobalTests(TwoTenantTestCase):
    """reorder_products_global: schrijft de Alles-volgorde naar Product.webshop_order."""

    def setUp(self) -> None:
        super().setUp()
        self.p_a = Product.objects.create(tenant=self.tenant, name="Appel", webshop_order=0)
        self.p_b = Product.objects.create(tenant=self.tenant, name="Banaan", webshop_order=1)
        self.p_c = Product.objects.create(tenant=self.tenant, name="Citroen", webshop_order=2)

    def test_writes_webshop_order(self) -> None:
        """De nieuwe volgorde wordt als 0, 1, 2 in webshop_order vastgelegd."""
        reorder_products_global(self.tenant, [self.p_c.pk, self.p_a.pk, self.p_b.pk])
        for product in (self.p_a, self.p_b, self.p_c):
            product.refresh_from_db()
        self.assertEqual(self.p_c.webshop_order, 0)
        self.assertEqual(self.p_a.webshop_order, 1)
        self.assertEqual(self.p_b.webshop_order, 2)

    def test_pco_untouched(self) -> None:
        """Een Alles-sort raakt ProductCategoryOrder NIET."""
        category = ProductCategory.objects.create(tenant=self.tenant, name="Brood")
        self.p_a.categories.add(category)
        ProductCategoryOrder.objects.create(
            tenant=self.tenant, product=self.p_a, category=category, order=5
        )
        reorder_products_global(self.tenant, [self.p_b.pk, self.p_a.pk, self.p_c.pk])
        self.assertEqual(
            ProductCategoryOrder.objects.get(product=self.p_a, category=category).order, 5
        )

    def test_foreign_tenant_id_raises(self) -> None:
        """Een product-ID van een andere tenant faalt fail-closed, geen save."""
        foreign = Product.objects.create(tenant=self.other_tenant, name="Extern", webshop_order=0)
        with self.assertRaises(ProductReorderError):
            reorder_products_global(self.tenant, [self.p_a.pk, foreign.pk])
        self.p_a.refresh_from_db()
        self.assertEqual(self.p_a.webshop_order, 0)

    def test_archived_id_raises(self) -> None:
        """Een gearchiveerd (niet webshop-zichtbaar) product faalt fail-closed."""
        archived = Product.objects.create(
            tenant=self.tenant, name="Oud", webshop_order=9, is_archived=True
        )
        with self.assertRaises(ProductReorderError):
            reorder_products_global(self.tenant, [self.p_a.pk, archived.pk])

    def test_variant_id_raises(self) -> None:
        """Een variant (niet top-level) faalt fail-closed."""
        variant = Product.objects.create(tenant=self.tenant, name="Variant", parent=self.p_b)
        with self.assertRaises(ProductReorderError):
            reorder_products_global(self.tenant, [self.p_a.pk, variant.pk])

    def test_shipping_fee_id_raises(self) -> None:
        """Een verzendkosten-product (niet webshop-zichtbaar) faalt fail-closed."""
        shipping = Product.objects.create(
            tenant=self.tenant, name="Verzendkosten", is_shipping_fee=True
        )
        with self.assertRaises(ProductReorderError):
            reorder_products_global(self.tenant, [self.p_a.pk, shipping.pk])
