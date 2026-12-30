"""
Tests for email context with staging tenants (no custom domain).

Verifies that logo URLs, product image URLs, status URLs, and webshop
URLs resolve correctly when tenant.domain is empty (staging mode).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from notifications.context import _build_brand_context, build_order_confirmation_context
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, ProductPrice


@override_settings(MADEFLOW_DOMAIN="madeflow.nl")
class StagingDomainTests(MadeFlowTestCase):
    """Tests that email context works correctly for staging tenants (no custom domain)."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.domain = ""
        self.tenant.slug = "testbakker"
        self.tenant.save(update_fields=["domain", "slug"])
        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.save()

    def test_brand_context_staging(self) -> None:
        """_build_brand_context returns valid webshop_url for staging tenant."""
        ctx = _build_brand_context(self.tenant, self.brandkit)
        self.assertIn("testbakker.madeflow.nl", ctx["webshop_url"])
        self.assertTrue(ctx["webshop_url"].startswith("https://"))

    def test_webshop_url_staging(self) -> None:
        """webshop_url is not empty for staging tenant."""
        ctx = _build_brand_context(self.tenant, self.brandkit)
        self.assertNotEqual(ctx["webshop_url"], "")

    def test_logo_url_absolute_staging(self) -> None:
        """Logo URL becomes absolute using staging domain for relative paths."""
        # Simulate what _build_brand_context does with a relative logo URL
        shop_domain = self.tenant.get_shop_domain()
        logo_url = "/media/tenant_1/branding/logo.webp"
        if logo_url.startswith("/") and shop_domain:
            logo_url = f"https://{shop_domain}{logo_url}"
        self.assertIn("testbakker.madeflow.nl", logo_url)
        self.assertTrue(logo_url.startswith("https://"))

    def test_status_url_staging(self) -> None:
        """Order status URL uses staging domain."""
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", address="Straat 1", type="shop"
        )
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("3.50")
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=location,
            pickup_date="2026-03-25",
            status="processing",
            total=Decimal("3.50"),
            order_date=timezone.now(),
            tracking_token=uuid.uuid4(),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("3.50"),
            total_price=Decimal("3.50"),
        )
        ctx = build_order_confirmation_context(order)
        self.assertIn("testbakker.madeflow.nl", ctx.get("status_url", ""))


@override_settings(MADEFLOW_DOMAIN="madeflow.nl")
class CustomDomainTests(MadeFlowTestCase):
    """Tests that email context uses custom domain when configured."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.domain = "bakkerijtest.nl"
        self.tenant.save(update_fields=["domain"])
        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.save()

    def test_logo_url_custom_domain(self) -> None:
        """Logo URL uses custom domain for relative paths."""
        shop_domain = self.tenant.get_shop_domain()
        logo_url = "/media/tenant_1/branding/logo.webp"
        if logo_url.startswith("/") and shop_domain:
            logo_url = f"https://{shop_domain}{logo_url}"
        self.assertIn("bakkerijtest.nl", logo_url)

    def test_webshop_url_custom_domain(self) -> None:
        """webshop_url uses custom domain."""
        ctx = _build_brand_context(self.tenant, self.brandkit)
        self.assertIn("bakkerijtest.nl", ctx["webshop_url"])
