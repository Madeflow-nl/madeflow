"""Tests voor build_shop_home_context: de gedeelde, request-vrije home-content.

Anti-drift fundament voor de onboarding-preview (COMMIT_1). Bewust een schone DB
(``delete_all_tenants`` + bare ``TestCase``), zelfde patroon als de andere
homepage-service-tests.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase, override_settings

from core.models import Tenant
from core.test_utils import delete_all_tenants
from orders.models import PickupLocation
from products.models import PriceCategory, Product, ProductPrice
from shop.services.homepage_service import build_shop_home_context


class BuildShopHomeContextTest(TestCase):
    """De builder levert de verwachte content-sleutels; geen request/SEO erin."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True, name="Bakkerij Test", slug="bakkerij-test", domain="test.nl"
        )
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        if not self.retail.is_default:
            self.retail.is_default = True
            self.retail.save(update_fields=["is_default"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Zuurdesem", is_active=True, sku="SKU-1"
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("4.25"), is_available=True
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )

    def test_returns_expected_content_keys(self) -> None:
        ctx = build_shop_home_context(self.tenant)
        for key in (
            "featured_products",
            "pickup_locations",
            "reviews",
            "review_score",
            "review_count",
            "faq_items",
            "showcase_cards",
            "announcement_text",
            "hero_title",
            "delivery_area_text",
            "free_shipping_display",
        ):
            self.assertIn(key, ctx)

    def test_excludes_request_dependent_seo(self) -> None:
        # SEO (meta/jsonld) is request-afhankelijk en blijft in de view.
        ctx = build_shop_home_context(self.tenant)
        self.assertNotIn("jsonld_data", ctx)

    def test_includes_active_product_and_location(self) -> None:
        ctx = build_shop_home_context(self.tenant)
        self.assertIn(self.product, list(ctx["featured_products"]))
        self.assertIn(self.location, list(ctx["pickup_locations"]))


@override_settings(ALLOWED_HOSTS=["*"])
class HomepageRenderRegressionTest(TestCase):
    """Na de extractie rendert de echte homepage nog steeds 200."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True, name="Koekenhuis", slug="koekenhuis", domain="koekenhuis.example"
        )

    def test_homepage_still_renders_200(self) -> None:
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)

    def test_locatie_met_een_afhaaldag_toont_de_dag_voluit(self) -> None:
        PickupLocation.objects.create(
            tenant=self.tenant, name="Afhaalpunt Vrijdag", is_active=True, open_days=[5]
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, '<span class="home-loc-day">vrijdag</span>', html=True)
