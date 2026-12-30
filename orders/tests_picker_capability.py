"""COMMIT_1: picker_query exposeert custom-text-capability + variant image_url.

De gedeelde picker-data (`_build_product_dict`) geeft nu mee wat de webshop al
exposeert: de persoonlijke-tekst-capability (`allows_custom_text`, fee excl/incl,
effectieve max-chars) en een variant-`image_url` met terugval op het hoofdproduct.
Plus een N+1-guard: `select_related("tenant")` voorkomt een query per product op
`effective_custom_text_max_chars()`.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from core.models import Tenant, TenantStaff
from orders.services.picker_query import get_picker_products_page
from products.models import PriceCategory, Product, ProductPrice, VatCategory


class _CapabilityBase(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="baker", password="pw")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.vat, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.09")}
        )
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "is_default": True, "display_order": 0},
        )

    def _product_dict(self, product: Product) -> dict[str, Any]:
        page = get_picker_products_page(self.tenant, "", 1, 50, None, "retail")
        return next(p for p in page["products"] if p["id"] == product.id)


class CustomTextCapabilityTests(_CapabilityBase):
    """picker_query: custom-text-capability-velden in de product-dict."""

    def test_product_with_custom_text_exposes_fee_and_max_chars(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="Taart",
            sku="TAART-1",
            vat_category=self.vat,
            allows_custom_text=True,
            custom_text_fee=Decimal("2.50"),
            custom_text_max_chars=20,
        )
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("10.00"))
        data = self._product_dict(product)
        self.assertTrue(data["allows_custom_text"])
        self.assertEqual(data["custom_text_fee"], "2.50")
        self.assertEqual(data["custom_text_fee_incl"], "2.73")  # 2.50 * 1.09
        self.assertEqual(data["custom_text_max_chars"], 20)

    def test_product_without_custom_text_is_fee_zero_and_tenant_default(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="BR-1", vat_category=self.vat
        )
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("3.00"))
        data = self._product_dict(product)
        self.assertFalse(data["allows_custom_text"])
        self.assertEqual(data["custom_text_fee"], "0.00")  # None-veilig
        self.assertEqual(data["custom_text_fee_incl"], "0.00")
        # Geen per-product override -> tenant-default (fail-closed, geen crash).
        self.assertEqual(data["custom_text_max_chars"], self.tenant.default_custom_text_max_chars)

    def test_no_n_plus_one_on_effective_max_chars(self) -> None:
        # Meerdere producten -> select_related("tenant") moet de per-product
        # tenant-query op effective_custom_text_max_chars wegnemen.
        for i in range(4):
            prod = Product.objects.create(
                tenant=self.tenant, name=f"Item {i}", sku=f"IT-{i}", vat_category=self.vat
            )
            ProductPrice.objects.create(product=prod, category=self.retail, price=Decimal("1.00"))
        with CaptureQueriesContext(connection) as ctx:
            get_picker_products_page(self.tenant, "", 1, 50, None, "retail")
        self.assertLess(len(ctx), 25)


class VariantImageFallbackTests(_CapabilityBase):
    """picker_query: variant-image_url met terugval op het hoofdproduct."""

    def setUp(self) -> None:
        super().setUp()
        self.parent = Product.objects.create(
            tenant=self.tenant, name="Stokbrood", sku="STOK-1", vat_category=self.vat
        )
        ProductPrice.objects.create(
            product=self.parent, category=self.retail, price=Decimal("4.50")
        )
        # .update() omzeilt save() (geen image-processing op een kale naam).
        Product.objects.filter(pk=self.parent.pk).update(image="products/parent.jpg")

    def _variant(self, variant_id: int) -> dict[str, Any]:
        data = self._product_dict(self.parent)
        return next(v for v in data["variants"] if v["id"] == variant_id)

    def test_variant_with_own_image_uses_own_url(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Stokbrood Groot",
            variant_name="Groot",
            sku="STOK-G",
            parent=self.parent,
            vat_category=self.vat,
        )
        ProductPrice.objects.create(product=variant, category=self.retail, price=Decimal("5.50"))
        Product.objects.filter(pk=variant.pk).update(image="products/variant.jpg")
        self.assertIn("variant.jpg", self._variant(variant.id)["image_url"])

    def test_variant_without_image_falls_back_to_parent(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Stokbrood Klein",
            variant_name="Klein",
            sku="STOK-K",
            parent=self.parent,
            vat_category=self.vat,
        )
        ProductPrice.objects.create(product=variant, category=self.retail, price=Decimal("3.50"))
        self.assertIn("parent.jpg", self._variant(variant.id)["image_url"])

    def test_variant_without_any_image_is_null(self) -> None:
        bare = Product.objects.create(
            tenant=self.tenant, name="Kaal", sku="KAAL-1", vat_category=self.vat
        )
        ProductPrice.objects.create(product=bare, category=self.retail, price=Decimal("2.00"))
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Kaal Variant",
            variant_name="Var",
            sku="KAAL-V",
            parent=bare,
            vat_category=self.vat,
        )
        ProductPrice.objects.create(product=variant, category=self.retail, price=Decimal("2.50"))
        page = get_picker_products_page(self.tenant, "", 1, 50, None, "retail")
        bare_dict = next(p for p in page["products"] if p["id"] == bare.id)
        var_dict = next(v for v in bare_dict["variants"] if v["id"] == variant.id)
        self.assertIsNone(var_dict["image_url"])
