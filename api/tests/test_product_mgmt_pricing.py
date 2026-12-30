"""Auto-gesplitst uit api/tests_product_api.py (3.2.4b, 2026-05-03)."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant, TenantStaff
from products.models import (
    PriceCategory,
    Product,
    ProductChangeLog,
    ProductPrice,
)


class ProductPriceToggleAPITest(ProductAPITestBase):
    """Test price availability toggle."""

    def test_toggle_is_available(self) -> None:
        """Toggle flips is_available."""
        product = Product.objects.create(name="Price Toggle", sku="PT-001", tenant=self.tenant)
        price = ProductPrice.objects.create(
            product=product, category=self.retail_cat, price=Decimal("5.00")
        )
        self.assertTrue(price.is_available)

        resp = self.api.patch(f"/api/product-prices/{price.pk}/toggle-available/")
        self.assertEqual(resp.status_code, 200)
        price.refresh_from_db()
        self.assertFalse(price.is_available)

    def test_toggle_preserves_price(self) -> None:
        """Toggle does not change the price value."""
        product = Product.objects.create(name="Price Preserve", sku="PP-001", tenant=self.tenant)
        price = ProductPrice.objects.create(
            product=product, category=self.retail_cat, price=Decimal("7.50")
        )
        self.api.patch(f"/api/product-prices/{price.pk}/toggle-available/")
        price.refresh_from_db()
        self.assertEqual(price.price, Decimal("7.50"))


class ProductPriceUpdateAPITest(ProductAPITestBase):
    """Tests for price updates via PATCH on ProductViewSet."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Prijs Test", sku="PR-001", tenant=self.tenant)
        self.existing_price = ProductPrice.objects.create(
            product=self.product, category=self.retail_cat, price=Decimal("6.50")
        )

    def test_update_existing_price(self) -> None:
        """PATCH with prices array updates existing price."""
        resp = self.api.patch(
            _url(self.product.pk),
            {"prices": [{"id": self.existing_price.pk, "price": "7.50", "is_available": True}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.existing_price.refresh_from_db()
        self.assertEqual(self.existing_price.price, Decimal("7.50"))

    def test_create_new_price(self) -> None:
        """PATCH with category (flat payload) creates new price."""
        wholesale = PriceCategory.objects.create(
            name="Wholesale", slug="wholesale", tenant=self.tenant, is_active=True
        )
        resp = self.api.patch(
            _url(self.product.pk),
            {"category": wholesale.pk, "price": "5.00", "is_available": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(
            ProductPrice.objects.filter(
                product=self.product, category=wholesale, price=Decimal("5.00")
            ).exists()
        )

    def test_negative_price_rejected(self) -> None:
        """PATCH with negative price returns 400."""
        resp = self.api.patch(
            _url(self.product.pk),
            {"prices": [{"id": self.existing_price.pk, "price": "-1.00"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_invalid_price_string_rejected(self) -> None:
        """PATCH with non-numeric price returns 400."""
        resp = self.api.patch(
            _url(self.product.pk),
            {"prices": [{"id": self.existing_price.pk, "price": "abc"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_nonexistent_category_rejected(self) -> None:
        """PATCH with non-existent category returns 400."""
        resp = self.api.patch(
            _url(self.product.pk),
            {"category": 99999, "price": "5.00"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_changelog_on_price_update(self) -> None:
        """PATCH price creates price_changed changelog entry."""
        self.api.patch(
            _url(self.product.pk),
            {"prices": [{"id": self.existing_price.pk, "price": "8.00"}]},
            format="json",
        )
        log = ProductChangeLog.objects.filter(product=self.product, action="price_changed").first()
        self.assertIsNotNone(log)
        assert log is not None
        self.assertEqual(log.changes["old_price"], "6.50")
        self.assertEqual(log.changes["new_price"], "8.00")

    def test_patch_without_prices_leaves_existing(self) -> None:
        """PATCH without prices array does not touch existing prices."""
        self.api.patch(
            _url(self.product.pk),
            {"name": "Renamed"},
            format="json",
        )
        self.existing_price.refresh_from_db()
        self.assertEqual(self.existing_price.price, Decimal("6.50"))


class ProductPriceRoundingAPITest(ProductAPITestBase):
    """Test BTW rounding consistency in price serializer."""

    def setUp(self) -> None:
        super().setUp()
        self.wholesale_cat = PriceCategory.objects.create(
            name="Wholesale",
            slug="wholesale",
            tenant=self.tenant,
            is_active=True,
            display_incl_vat=False,
        )

    def test_wholesale_excl_roundtrip_9pct(self) -> None:
        """Wholesale price 2.00 excl -> incl -> excl stays 2.00 (9% BTW)."""
        product = Product.objects.create(
            name="Roundtrip Test",
            sku="RT-001",
            vat_category=self.vat_laag,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=product, category=self.wholesale_cat, price=Decimal("2.00")
        )
        data = self.api.get(_url(product.pk)).json()
        ws_price = next(p for p in data["prices"] if p["category_slug"] == "wholesale")
        self.assertEqual(ws_price["price_excl"], "2.00")
        self.assertEqual(ws_price["price_incl"], "2.18")

    def test_retail_excl_roundtrip_9pct(self) -> None:
        """Retail price 3.50 excl -> incl = 3.50 * 1.09 = 3.82 (9% BTW)."""
        product = Product.objects.create(
            name="Retail Roundtrip",
            sku="RR-001",
            vat_category=self.vat_laag,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=product, category=self.retail_cat, price=Decimal("3.50")
        )
        data = self.api.get(_url(product.pk)).json()
        rt_price = next(p for p in data["prices"] if p["category_slug"] == "retail")
        self.assertEqual(rt_price["price_excl"], "3.50")
        self.assertEqual(rt_price["price_incl"], "3.82")

    def test_rounding_half_up_not_bankers(self) -> None:
        """Verify ROUND_HALF_UP: 2.50 * 1.09 = 2.725 -> 2.73, not 2.72."""
        product = Product.objects.create(
            name="Banker Test",
            sku="BK-001",
            vat_category=self.vat_laag,
            tenant=self.tenant,
        )
        # 2.50 excl * 1.09 = 2.725 -> ROUND_HALF_UP = 2.73 (banker's = 2.72)
        ProductPrice.objects.create(
            product=product, category=self.wholesale_cat, price=Decimal("2.50")
        )
        data = self.api.get(_url(product.pk)).json()
        ws_price = next(p for p in data["prices"] if p["category_slug"] == "wholesale")
        self.assertEqual(ws_price["price_incl"], "2.73")

    def test_serializer_excl_incl_consistency(self) -> None:
        """Stored wholesale price survives excl->incl->excl without cent loss."""
        product = Product.objects.create(
            name="Consistency",
            sku="CS-001",
            vat_category=self.vat_laag,
            tenant=self.tenant,
        )
        for price_str in ["1.83", "2.00", "5.55", "10.99"]:
            pp = ProductPrice.objects.create(
                product=product,
                category=self.wholesale_cat,
                price=Decimal(price_str),
            )
            data = self.api.get(_url(product.pk)).json()
            ws = next(p for p in data["prices"] if p["id"] == pp.pk)
            self.assertEqual(ws["price_excl"], price_str)
            pp.delete()


class ProductPriceCommaDecimalAPITest(ProductAPITestBase):
    """Tests for comma-decimal normalization in _process_prices."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Komma Test", sku="KT-001", tenant=self.tenant)

    def test_process_prices_comma_decimal(self) -> None:
        """Prijs met komma-decimaal moet correct opgeslagen worden."""
        self.api.patch(
            _url(self.product.pk),
            {"category": self.retail_cat.pk, "price": "3,50", "is_available": True},
            format="json",
        )
        pp = ProductPrice.objects.get(product=self.product, category=self.retail_cat)
        self.assertEqual(pp.price, Decimal("3.50"))

    def test_process_prices_dot_decimal(self) -> None:
        """Prijs met punt-decimaal moet correct opgeslagen worden."""
        self.api.patch(
            _url(self.product.pk),
            {"category": self.retail_cat.pk, "price": "3.50", "is_available": True},
            format="json",
        )
        pp = ProductPrice.objects.get(product=self.product, category=self.retail_cat)
        self.assertEqual(pp.price, Decimal("3.50"))

    def test_process_prices_sub_euro_comma(self) -> None:
        """Prijs onder 1 euro met komma moet correct opgeslagen worden."""
        self.api.patch(
            _url(self.product.pk),
            {"category": self.retail_cat.pk, "price": "0,50", "is_available": True},
            format="json",
        )
        pp = ProductPrice.objects.get(product=self.product, category=self.retail_cat)
        self.assertEqual(pp.price, Decimal("0.50"))

    def test_create_product_then_patch_all_prices(self) -> None:
        """Na POST + PATCH moeten alle prijscategorieen een ProductPrice hebben."""
        # Maak extra prijscategorie aan
        wholesale = PriceCategory.objects.create(
            name="Wholesale", slug="wholesale-ct", tenant=self.tenant, is_active=True
        )
        active_cats = PriceCategory.objects.filter(tenant=self.tenant, is_active=True)

        # POST nieuw product
        data = self.api.post(
            _url(), {"name": "Volledig Geprijsd", "vat_category": self.vat_laag.pk}, format="json"
        ).json()
        product_id = data["id"]

        # PATCH met prijs voor elke actieve PriceCategory
        for cat in active_cats:
            self.api.patch(
                _url(product_id),
                {"category": cat.pk, "price": "2,50", "is_available": True},
                format="json",
            )

        self.assertEqual(
            ProductPrice.objects.filter(product_id=product_id).count(),
            active_cats.count(),
        )


class ProductWebshopToggleTest(TestCase):
    """Test bulk webshop toggle endpoint."""

    def setUp(self) -> None:
        self.api_client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.user = User.objects.create_user(username="admin", password="admin")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.api_client.force_authenticate(user=self.user)
        self.retail = PriceCategory.objects.get(slug="retail")
        self.wholesale = PriceCategory.objects.create(
            name="Wholesale", slug="wholesale", display_incl_vat=False, tenant=self.tenant
        )
        self.product = Product.objects.create(
            name="Test", sku="T01", is_active=True, tenant=self.tenant
        )
        self.price1 = ProductPrice.objects.create(
            product=self.product,
            category=self.retail,
            price=Decimal("3.50"),
            is_available=False,
        )
        self.price2 = ProductPrice.objects.create(
            product=self.product,
            category=self.wholesale,
            price=Decimal("5.00"),
            is_available=False,
        )

    def test_product_webshop_toggle_on(self) -> None:
        """PATCH /api/products/manage/<pk>/webshop/ sets all prices is_available=True."""
        response = self.api_client.patch(
            f"/api/products/manage/{self.product.pk}/webshop/",
            {"show": True},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.price1.refresh_from_db()
        self.price2.refresh_from_db()
        self.assertTrue(self.price1.is_available)
        self.assertTrue(self.price2.is_available)

    def test_product_webshop_toggle_off(self) -> None:
        """PATCH /api/products/manage/<pk>/webshop/ sets all prices is_available=False."""
        self.price1.is_available = True
        self.price1.save(update_fields=["is_available"])
        self.price2.is_available = True
        self.price2.save(update_fields=["is_available"])
        response = self.api_client.patch(
            f"/api/products/manage/{self.product.pk}/webshop/",
            {"show": False},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.price1.refresh_from_db()
        self.price2.refresh_from_db()
        self.assertFalse(self.price1.is_available)
        self.assertFalse(self.price2.is_available)

    def test_product_webshop_toggle_requires_show_field(self) -> None:
        """PATCH without 'show' field returns 400."""
        response = self.api_client.patch(
            f"/api/products/manage/{self.product.pk}/webshop/",
            {},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
