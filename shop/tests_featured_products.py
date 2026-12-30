from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from core.test_utils import delete_all_tenants
from products.models import PriceCategory, Product, ProductCategory, ProductPrice
from shop.services.homepage_service import get_featured_products


class GetFeaturedProductsTest(TestCase):
    """Tests for the get_featured_products homepage service."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Bakkerij Test",
            slug="bakkerij-test",
            domain="test.nl",
            featured_product_count=3,
        )
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        if not self.retail.is_default:
            self.retail.is_default = True
            self.retail.save(update_fields=["is_default"])

    # ── helpers ──────────────────────────────────────────

    def _make_product(self, name: str, **kwargs: object) -> Product:
        defaults = {
            "tenant": self.tenant,
            "is_active": True,
            "is_featured": False,
            "sku": f"SKU-{name}",
        }
        defaults.update(kwargs)
        product = Product.objects.create(name=name, **defaults)
        # Create retail price so product passes is_available filter
        if defaults.get("is_shipping_fee") is not True:
            ProductPrice.objects.create(
                product=product,
                category=self.retail,
                price=Decimal("5.00"),
            )
        return product

    # ── tests ────────────────────────────────────────────

    def test_kassa_only_excluded_from_featured(self) -> None:
        """Een alleen-kassa-product (eigen vlag of via categorie) staat niet in featured."""
        normal = self._make_product("Brood", is_featured=True)
        own_flag = self._make_product("Balie", is_featured=True, hide_from_webshop=True)
        via_cat = self._make_product("Taart", is_featured=True)
        balie_cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        via_cat.categories.add(balie_cat)
        ids = [p.id for p in get_featured_products(self.tenant)]
        self.assertIn(normal.id, ids)
        self.assertNotIn(own_flag.id, ids)
        self.assertNotIn(via_cat.id, ids)

    def test_featured_products_returned(self) -> None:
        """Products marked is_featured are returned."""
        p1 = self._make_product("Brood A", is_featured=True)
        p2 = self._make_product("Brood B", is_featured=True)
        self._make_product("Brood C", is_featured=False)

        result = get_featured_products(self.tenant)
        result_ids = {p.id for p in result}

        self.assertTrue(result_ids <= {p1.id, p2.id})
        self.assertLessEqual(len(result), 3)

    def test_fallback_to_newest_when_none_featured(self) -> None:
        """When no products are featured, newest active products are returned."""
        p1 = self._make_product("Oud")
        p2 = self._make_product("Middel")
        p3 = self._make_product("Nieuw")

        result = get_featured_products(self.tenant)
        result_ids = [p.id for p in result]

        # Should return newest first
        self.assertEqual(result_ids, [p3.id, p2.id, p1.id])

    def test_tenant_isolation(self) -> None:
        """Featured products from another tenant are not returned."""
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="andere-bakkerij",
            domain="ander.nl",
        )
        self._make_product("Featured Ander", tenant=other_tenant, is_featured=True, sku="SKU-OTHER")
        self._make_product("Eigen Product", is_featured=True)

        result = get_featured_products(self.tenant)

        for p in result:
            self.assertEqual(p.tenant_id, self.tenant.id)

    def test_setting_respects_count(self) -> None:
        """featured_product_count setting limits the number of returned products."""
        self.tenant.featured_product_count = 2
        self.tenant.save()

        for i in range(5):
            self._make_product(f"Featured {i}", is_featured=True)

        result = get_featured_products(self.tenant)
        self.assertEqual(len(result), 2)

    def test_inactive_featured_not_returned(self) -> None:
        """Inactive products are excluded even if featured."""
        self._make_product("Actief Featured", is_featured=True)
        self._make_product("Inactief Featured", is_featured=True, is_active=False)

        result = get_featured_products(self.tenant)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].name, "Actief Featured")

    def test_shipping_fee_excluded(self) -> None:
        """Shipping fee products are excluded even if featured."""
        self._make_product("Normaal", is_featured=True)
        self._make_product("Verzendkosten", is_featured=True, is_shipping_fee=True)

        result = get_featured_products(self.tenant)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].name, "Normaal")

    def test_random_rotation_when_more_than_count(self) -> None:
        """When more featured products than count, a subset is returned."""
        self.tenant.featured_product_count = 3
        self.tenant.save()

        products = [self._make_product(f"P{i}", is_featured=True) for i in range(6)]
        all_ids = {p.id for p in products}

        result = get_featured_products(self.tenant)

        self.assertEqual(len(result), 3)
        result_ids = {p.id for p in result}
        self.assertTrue(result_ids <= all_ids)
