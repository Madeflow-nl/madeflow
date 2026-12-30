from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Tenant
from core.test_utils import delete_all_tenants
from customers.models import Customer
from orders.models import Order, PickupLocation
from payments.models import Payment
from products.models import PriceCategory, Product, ProductPrice


def _make_retail_price(tenant: Tenant, product: Product) -> ProductPrice:
    """Helper: create a retail ProductPrice so product passes webshop availability filter."""
    cat, _ = PriceCategory.objects.get_or_create(
        tenant=tenant,
        slug="retail",
        defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
    )
    if not cat.is_default:
        cat.is_default = True
        cat.save(update_fields=["is_default"])
    return ProductPrice.objects.create(product=product, category=cat, price=Decimal("5.00"))


@override_settings(ALLOWED_HOSTS=["*"])
class TenantRoutingMiddlewareTest(TestCase):
    """Test that Host header routes to correct URL config."""

    def setUp(self) -> None:
        """Create a tenant with a shop domain."""
        # Tenant is singleton — delete any existing first
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Test Bakery",
            slug="test-bakery",
            domain="koekenhuis.example",
        )

    def test_shop_domain_returns_shop_page(self) -> None:
        """Request to shop domain should use shop urlconf."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)
        # Homepage shows tenant name
        self.assertIn(b"Test Bakery", response.content)

    def test_backoffice_domain_returns_login_redirect(self) -> None:
        """Request to backoffice domain should use backoffice urlconf."""
        response = self.client.get("/", HTTP_HOST="backoffice.koekenhuis.example")
        # Dashboard requires login, so should redirect
        self.assertEqual(response.status_code, 302)

    def test_shop_cart_url_redirects(self) -> None:
        """Cart URL should redirect to checkout on shop domain."""
        response = self.client.get("/winkelwagen/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 302)

    def test_shop_checkout_url_works(self) -> None:
        """Checkout URL should work on shop domain."""
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)

    def test_shop_api_accessible(self) -> None:
        """API endpoints should work on shop domain."""
        response = self.client.get("/api/health/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)

    def test_admin_not_accessible_on_shop_domain(self) -> None:
        """Admin should NOT be accessible on shop domain."""
        response = self.client.get("/admin/", HTTP_HOST="koekenhuis.example")
        self.assertIn(response.status_code, [404, 301])  # Not found or redirect to missing URL

    def test_unknown_domain_without_tenant_is_rejected(self) -> None:
        """Een onbekende externe host krijgt geen backoffice-fallback."""
        delete_all_tenants()
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        # Externe hosts worden zonder expliciete koppeling geweigerd.
        self.assertEqual(response.status_code, 404)


@override_settings(ALLOWED_HOSTS=["*"])
class WebshopTemplateTest(TestCase):
    """Test that webshop templates render with BrandKit data."""

    def setUp(self) -> None:
        """Create a tenant with a shop domain."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )

    def test_products_page_contains_tenant_name(self) -> None:
        """Products page should contain tenant name."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Koekenhuis")

    def test_products_page_has_alpine_js(self) -> None:
        """Products page should include Alpine.js."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "alpinejs")

    def test_products_page_has_brandkit_css_vars(self) -> None:
        """Products page should link to BrandKit CSS."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "brandkit.css")

    def test_cart_page_redirects(self) -> None:
        """Cart URL should redirect to checkout."""
        response = self.client.get("/winkelwagen/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/bestellen/", response.url)  # type: ignore[attr-defined]

    def test_checkout_page_renders(self) -> None:
        """Checkout page should render with title."""
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Afrekenen")

    def test_context_processor_without_tenant(self) -> None:
        """Context processor should not crash if no Tenant exists."""
        delete_all_tenants()
        # Backoffice request (no shop domain) — should still work
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)


@override_settings(ALLOWED_HOSTS=["*"])
class ProductListPageTest(TestCase):
    """Test the product list page rendering."""

    def setUp(self) -> None:
        """Create a tenant with a shop domain."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )

    def test_products_page_has_alpine_data(self) -> None:
        """Products page should have Alpine.js x-data for product loading."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "x-data")

    def test_products_page_loads_js_bundle(self) -> None:
        """Products page should include the products-page.js bundle (contains fetch + filter logic)."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "products-page.js")

    def test_products_page_js_bundle_references_apis(self) -> None:
        """products-page.js bundle still references /api/products/ and /api/categories/ endpoints."""
        js_path = Path(settings.BASE_DIR) / "static" / "js" / "webshop" / "products-page.js"
        content = js_path.read_text()
        self.assertIn("/api/products/", content)
        self.assertIn("/api/categories/", content)

    def test_products_page_has_cart_functionality(self) -> None:
        """Products page should have add-to-cart functionality."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "addToCart")

    def test_products_page_has_cart_badge(self) -> None:
        """Products page should have cart badge in header."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "cart-updated")


@override_settings(ALLOWED_HOSTS=["*"])
class HomepageTest(TestCase):
    """Test the homepage rendering."""

    def setUp(self) -> None:
        from django.core.cache import cache

        from branding.models import ShowcaseCard

        cache.clear()
        delete_all_tenants()
        ShowcaseCard.objects.all().delete()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )

    def test_homepage_renders(self) -> None:
        """Homepage should render successfully."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)

    def test_homepage_contains_tenant_name(self) -> None:
        """Homepage should contain tenant name."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Koekenhuis")

    def test_homepage_has_hero(self) -> None:
        """Homepage should have hero section."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "home-hero")

    def test_homepage_has_assortiment_link(self) -> None:
        """Homepage should link to assortiment."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "/assortiment/")

    def test_homepage_without_products(self) -> None:
        """Homepage should render gracefully without products."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)
        # No featured products section when DB is empty
        self.assertNotContains(response, "home-products-grid")

    def test_homepage_with_products(self) -> None:
        """Homepage should show featured products when available."""
        p = Product.objects.create(name="Testbrood", is_active=True, tenant=self.tenant)
        _make_retail_price(self.tenant, p)
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Testbrood")

    def test_homepage_has_footer(self) -> None:
        """Homepage should have shared footer partial."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'class="footer"')
        self.assertContains(response, "footer-grid")

    def test_footer_shows_kvk_and_btw_when_set(self) -> None:
        """Footer should show KvK and BTW numbers (Mollie/wettelijke site-eis)."""
        self.tenant.kvk_number = "61234567"
        self.tenant.btw_number = "NL001234567B01"
        self.tenant.save()
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "KvK 61234567")
        self.assertContains(response, "BTW NL001234567B01")

    def test_footer_hides_kvk_and_btw_when_empty(self) -> None:
        """Footer should not render empty KvK/BTW lines."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "KvK")
        self.assertNotContains(response, "BTW")

    def test_homepage_excludes_shipping_fee_product(self) -> None:
        """Shipping fee product should NOT appear in featured products."""
        p = Product.objects.create(name="Normaal brood", is_active=True, tenant=self.tenant)
        _make_retail_price(self.tenant, p)
        Product.objects.create(
            name="Verzendkosten",
            is_active=True,
            is_shipping_fee=True,
            tenant=self.tenant,
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Normaal brood")
        self.assertNotContains(response, "Verzendkosten")

    def test_homepage_uses_retail_price(self) -> None:
        """Featured products should use get_retail_price() from ProductPrice."""
        from decimal import Decimal

        from products.models import PriceCategory, Product, ProductPrice

        product = Product.objects.create(
            name="Prijstest brood",
            is_active=True,
            tenant=self.tenant,
        )
        retail_cat, _created = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "is_default": True},
        )
        if not retail_cat.is_default:
            retail_cat.is_default = True
            retail_cat.save(update_fields=["is_default"])
        ProductPrice.objects.create(
            product=product,
            category=retail_cat,
            price=Decimal("7.50"),
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "7,50")  # Dutch locale uses comma
        self.assertNotContains(response, "5,00")
        # "7,500000" bevat "7,50", dus zonder deze regel bleef deze test groen
        # terwijl de prijs met zes decimalen op de pagina stond.
        self.assertNotContains(response, "7,500000")

    def test_homepage_retail_price_incl_vat(self) -> None:
        """Featured products with vat_category show incl BTW price."""
        from decimal import Decimal

        from products.models import PriceCategory, Product, ProductPrice, VatCategory

        vat_low, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            name="Laag",
            defaults={"slug": "laag", "rate": Decimal("0.09")},
        )
        product = Product.objects.create(
            name="BTW test brood",
            is_active=True,
            vat_category=vat_low,
            tenant=self.tenant,
        )
        retail_cat, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "is_default": True, "display_incl_vat": True},
        )
        if not retail_cat.is_default:
            retail_cat.is_default = True
            retail_cat.save(update_fields=["is_default"])
        if not retail_cat.display_incl_vat:
            retail_cat.display_incl_vat = True
            retail_cat.save(update_fields=["display_incl_vat"])
        ProductPrice.objects.create(
            product=product,
            category=retail_cat,
            price=Decimal("10.00"),
        )
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        # 10.00 * 1.09 = 10.90 → Dutch locale: 10,90
        self.assertContains(response, "10,90")

    def test_homepage_context_has_new_variables(self) -> None:
        """Homepage context should include all new section variables."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        ctx = response.context
        for key in (
            "announcement_text",
            "reviews",
            "review_score",
            "review_count",
            # Over ons (angled cards)
            "about_photo",
            "about_photo_caption",
            "about_heading",
            "about_text",
            "about_link_url",
            "about_link_text",
            # Uit de bakkerij (showcase cards)
            "showcase_cards",
            "whatsapp_number",
        ):
            self.assertIn(key, ctx, f"Missing context variable: {key}")

    def test_homepage_conditional_sections_hidden_by_default(self) -> None:
        """Conditional sections should not render with empty defaults."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "announce")
        self.assertNotContains(response, "home-reviews-section")
        self.assertNotContains(response, "wa-float")
        # Angled cards (Over ons + Uit de bakkerij) hidden when fields empty
        self.assertNotContains(response, 'class="angled"')
        self.assertNotContains(response, 'class="angled"')

    def test_homepage_has_anchor_nav(self) -> None:
        """Homepage header should have navigation links."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "/assortiment/")
        self.assertContains(response, "#locaties")

    def test_homepage_has_smooth_scroll(self) -> None:
        """Homepage should include smooth scroll CSS (now in style.css)."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "style.css")

    def test_homepage_nav_no_active_class(self) -> None:
        """Homepage nav links should NOT have active class (homepage is not assortiment)."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, 'class="active"')

    def test_homepage_full_mode_renders_landing(self) -> None:
        """Full mode: homepage renders landing page (200)."""
        self.tenant.hosting_mode = Tenant.HOSTING_FULL
        self.tenant.save()
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)

    def test_homepage_module_mode_redirects_to_order_landing(self) -> None:
        """Module mode: homepage redirects to order landing page (302)."""
        self.tenant.hosting_mode = Tenant.HOSTING_MODULE
        self.tenant.save()
        response = self.client.get("/", HTTP_HOST="bestellen.koekenhuis.example")
        self.assertRedirects(
            response, "/bestellen/start/", status_code=302, fetch_redirect_response=False
        )


@override_settings(ALLOWED_HOSTS=["*"])
class ShowcaseSectionTest(TestCase):
    """Test 'Uit de bakkerij' showcase section on homepage."""

    def setUp(self) -> None:
        """Create tenant for tests."""
        from django.core.cache import cache

        from branding.models import ShowcaseCard

        cache.clear()
        delete_all_tenants()
        ShowcaseCard.objects.all().delete()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )

    def _create_test_image(self) -> SimpleUploadedFile:
        """Create a simple test JPEG image."""
        from io import BytesIO

        from PIL import Image as PILImage

        image = PILImage.new("RGB", (100, 75), color="green")
        buffer = BytesIO()
        image.save(buffer, format="JPEG")
        buffer.seek(0)
        return SimpleUploadedFile("showcase.jpg", buffer.read(), content_type="image/jpeg")

    def test_showcase_hidden_when_no_cards(self) -> None:
        """Showcase section hidden when no cards exist."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, 'id="bakkerij"')

    def test_showcase_shown_with_one_card(self) -> None:
        """Showcase section shown with one card (static, no carousel)."""
        from branding.models import ShowcaseCard

        ShowcaseCard.objects.create(
            tenant=self.tenant,
            image=self._create_test_image(),
            quote="Het deeg heeft de hele nacht de tijd gehad.",
            caption="Half vijf. De oven is warm.",
            signature="- Jan",
        )

        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'id="bakkerij"')
        self.assertContains(response, "Uit de bakkerij")
        self.assertContains(response, "Het deeg heeft de hele nacht de tijd gehad.")
        self.assertContains(response, "Half vijf. De oven is warm.")
        self.assertContains(response, "- Jan")

    def test_showcase_hidden_when_all_inactive(self) -> None:
        """Showcase section hidden when all cards are inactive."""
        from branding.models import ShowcaseCard

        ShowcaseCard.objects.create(
            tenant=self.tenant,
            image=self._create_test_image(),
            quote="Test quote",
            is_active=False,
        )

        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, 'id="bakkerij"')

    def test_showcase_carousel_with_multiple_cards(self) -> None:
        """Showcase section shows carousel with 2+ cards."""
        from branding.models import ShowcaseCard

        ShowcaseCard.objects.create(
            tenant=self.tenant,
            image=self._create_test_image(),
            quote="Eerste kaart",
            sort_order=0,
        )
        ShowcaseCard.objects.create(
            tenant=self.tenant,
            image=self._create_test_image(),
            quote="Tweede kaart",
            sort_order=1,
        )

        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'id="bakkerij"')
        self.assertContains(response, "Eerste kaart")
        self.assertContains(response, "Tweede kaart")

    def test_showcase_max_four_active_cards(self) -> None:
        """Cannot create more than 4 active showcase cards."""
        from django.core.exceptions import ValidationError as DjangoValidationError

        from branding.models import ShowcaseCard

        for i in range(4):
            ShowcaseCard.objects.create(
                tenant=self.tenant,
                image=self._create_test_image(),
                quote=f"Kaart {i + 1}",
                sort_order=i,
            )

        with self.assertRaises(DjangoValidationError):
            ShowcaseCard.objects.create(
                tenant=self.tenant,
                image=self._create_test_image(),
                quote="Kaart 5 (te veel)",
                sort_order=4,
            )

    def test_instagram_link_shown_when_set(self) -> None:
        """Instagram link shown when tenant has social_instagram."""
        from branding.models import ShowcaseCard

        self.tenant.social_instagram = "https://instagram.com/koekenhuis"
        self.tenant.save()

        ShowcaseCard.objects.create(
            tenant=self.tenant,
            image=self._create_test_image(),
            quote="Test",
        )

        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "instagram.com/koekenhuis")
        self.assertContains(response, "Volg ons op Instagram")

    def test_instagram_link_hidden_when_empty(self) -> None:
        """Instagram link hidden when tenant has no social_instagram."""
        from branding.models import ShowcaseCard

        self.tenant.social_instagram = ""
        self.tenant.save()

        ShowcaseCard.objects.create(
            tenant=self.tenant,
            image=self._create_test_image(),
            quote="Test",
        )

        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "Volg ons op Instagram")


@override_settings(ALLOWED_HOSTS=["*"])
class CartRedirectTest(TestCase):
    """Test that cart URL redirects to checkout (sidebar IS the cart)."""

    def setUp(self) -> None:
        """Create a tenant with a shop domain."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )

    def test_cart_redirects_to_checkout(self) -> None:
        """Cart URL should redirect to checkout page."""
        response = self.client.get("/winkelwagen/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/bestellen/", response.url)  # type: ignore[attr-defined]


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutPageTest(TestCase):
    """Test the checkout page rendering."""

    def setUp(self) -> None:
        """Create a tenant with a shop domain."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )

    def test_checkout_page_renders(self) -> None:
        """Checkout page should render successfully."""
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)

    def test_checkout_page_has_customer_form(self) -> None:
        """Checkout page should have customer form fields."""
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "customerName")
        self.assertContains(response, "customerEmail")

    def test_checkout_has_fulfilment_toggle(self) -> None:
        """Checkout page should have pickup and delivery options."""
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "pickup")
        self.assertContains(response, "delivery")

    def test_checkout_has_checkout_config_fetch(self) -> None:
        """Checkout page should load external checkout.js (contains API calls)."""
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "checkout.js")

    def test_checkout_has_pickup_locations_fetch(self) -> None:
        """Checkout page should use checkout Alpine component."""
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'x-data="checkout(')

    def test_checkout_posts_to_orders_api(self) -> None:
        """De checkout-JS plaatst de bestelling via /api/orders/ na de betaalkeuze.

        Sinds 17b846b7d (één betaalkeuze op elke breedte) staat submitOrder niet meer in de
        HTML: de keuze stuurt ``checkout-confirm`` en checkout.js post dan naar de API.
        """
        js = (Path(settings.BASE_DIR) / "static" / "js" / "webshop" / "checkout.js").read_text()
        self.assertIn("window.addEventListener('checkout-confirm', () => this.submitOrder());", js)
        # Via de helper met herkansing voor de botcontrole (static/js/webshop/turnstile-retry.js).
        self.assertIn("TurnstileRetry.postJson('/api/orders/', payload)", js)
        helper = (
            Path(settings.BASE_DIR) / "static" / "js" / "webshop" / "turnstile-retry.js"
        ).read_text()
        self.assertIn("fetch(url,", helper)

    def test_checkout_has_submit_button(self) -> None:
        """De betaalknop in blok 3 opent de betaalkeuze."""
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, '@click="requestPayment()"')

    def test_checkout_has_delivery_fields(self) -> None:
        """Checkout page should have delivery address fields."""
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "shippingAddress")
        self.assertContains(response, "shippingPostcode")
        self.assertContains(response, "shippingCity")


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutUpsellTest(TestCase):
    """Test upsell section at checkout."""

    def setUp(self) -> None:
        """Create tenant and test data."""
        from django.core.cache import cache

        from branding.models import BrandKit
        from products.models import ProductCategory

        # BrandKit-cache mag geen vorige/volgende fixture met hetzelfde tenant-id raken.
        cache.clear()
        self.addCleanup(cache.clear)
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )
        self.upsell_category = ProductCategory.objects.create(
            name="Koekjes",
            is_active=True,
            show_in_pos=True,
            tenant=self.tenant,
        )
        self.product1 = Product.objects.create(
            name="Speculaas",
            is_active=True,
            tenant=self.tenant,
        )
        self.product1.categories.add(self.upsell_category)
        _make_retail_price(self.tenant, self.product1)
        self.product2 = Product.objects.create(
            name="Croissant",
            is_active=True,
            tenant=self.tenant,
        )
        self.product2.categories.add(self.upsell_category)
        _make_retail_price(self.tenant, self.product2)
        self.product3 = Product.objects.create(
            name="Brownie",
            is_active=True,
            tenant=self.tenant,
        )
        self.product3.categories.add(self.upsell_category)
        _make_retail_price(self.tenant, self.product3)
        self.product4 = Product.objects.create(
            name="Muffin",
            is_active=True,
            tenant=self.tenant,
        )
        self.product4.categories.add(self.upsell_category)
        _make_retail_price(self.tenant, self.product4)
        self.brandkit = BrandKit.load(self.tenant)

    def test_upsell_not_shown_without_category(self) -> None:
        """Upsell section should not show when no category is set."""
        self.brandkit.upsell_category = None
        self.brandkit.save()
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "upsell-section")

    def test_upsell_shown_with_category(self) -> None:
        """Upsell section should show when category is set."""
        self.brandkit.upsell_category = self.upsell_category
        self.brandkit.save()
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "upsell-section")
        self.assertContains(response, "Lekker voor bij de koffie?")

    def test_upsell_returns_max_3_products(self) -> None:
        """Upsell should return max 3 products."""
        self.brandkit.upsell_category = self.upsell_category
        self.brandkit.save()
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        # Check that upsell_products context has max 3 items (now JSON string)
        import json

        upsell_products = json.loads(response.context.get("upsell_products", "[]"))
        self.assertLessEqual(len(upsell_products), 3)
        self.assertGreater(len(upsell_products), 0)

    def test_upsell_product_name_is_escaped_no_attribute_breakout(self) -> None:
        """XSS-hardening: een productnaam met attribuut-breakout wordt ge-escaped.

        De upsell-JSON staat in een ``x-data``-attribuut. Zonder auto-escape kan
        een ``"`` in de naam uit het attribuut breken en JS uitvoeren bij elke
        shopbezoeker. Eigen upsell-categorie met één product maakt de selectie
        deterministisch (de view slice't ``order_by("?")[:2]``).
        """
        from products.models import ProductCategory

        payload_category = ProductCategory.objects.create(
            name="XSS-test",
            is_active=True,
            show_in_pos=True,
            tenant=self.tenant,
        )
        evil = Product.objects.create(
            name='pistolet"><img src=x onerror=alert(1)>',
            is_active=True,
            tenant=self.tenant,
        )
        evil.categories.add(payload_category)
        _make_retail_price(self.tenant, evil)
        self.brandkit.upsell_category = payload_category
        self.brandkit.save()

        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "upsell-section")
        # De rauwe img-tag mag niet uitvoerbaar in de HTML staan; auto-escape
        # zet < en > om naar entities (json.dumps escapet de " al tot \").
        self.assertNotContains(response, "<img src=x onerror=alert(1)>")
        self.assertContains(response, "&lt;img src=x onerror=alert(1)&gt;")


@override_settings(ALLOWED_HOSTS=["*"])
class PaymentReturnTest(TestCase):
    """Test the payment return page (E6)."""

    def setUp(self) -> None:
        """Create a tenant, customer, and order with payment."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            id=1,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.plain_token = self.order.set_tracking_token()
        self.order.save()

    def test_return_paid_redirects_to_confirmation(self) -> None:
        """Paid payment redirects to confirmation page."""
        Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_test_paid",
            amount=Decimal("25.00"),
            status="paid",
        )
        response = self.client.get(
            f"/betaling/terug/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn(self.plain_token, response.url)  # type: ignore[attr-defined]

    def test_return_failed_redirects_to_failed_page(self) -> None:
        """Failed payment redirects to payment failed page."""
        Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_test_failed",
            amount=Decimal("25.00"),
            status="failed",
        )
        response = self.client.get(
            f"/betaling/terug/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("mislukt", response.url)  # type: ignore[attr-defined]

    @mock.patch("shop.views.status.PaymentService")
    def test_return_pending_shows_abandoned_page(self, mock_service_class: mock.MagicMock) -> None:
        """Pending payment that is still open at Mollie shows abandoned page."""
        payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_test_pending",
            amount=Decimal("25.00"),
            status="pending",
        )
        mock_service = mock_service_class.return_value
        mock_service.process_webhook.return_value = payment
        response = self.client.get(
            f"/betaling/terug/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "nog niet afgerond")

    def test_return_no_payment_redirects_to_failed(self) -> None:
        """No payment found redirects to failed page."""
        response = self.client.get(
            f"/betaling/terug/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("mislukt", response.url)  # type: ignore[attr-defined]


@override_settings(ALLOWED_HOSTS=["*"])
class ConfirmationPageTest(TestCase):
    """Test the confirmation page (E7)."""

    def setUp(self) -> None:
        """Create a tenant, customer, and order."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            id=1,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.plain_token = self.order.set_tracking_token()
        self.order.save()

    def test_confirmation_page_renders(self) -> None:
        """Confirmation page should render successfully."""
        response = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 200)

    def test_confirmation_page_shows_order_number(self) -> None:
        """Confirmation page should show order number."""
        assert self.order.order_number is not None
        response = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertContains(response, self.order.order_number)

    def test_confirmation_page_shows_thank_you(self) -> None:
        """Confirmation page should show thank you message."""
        response = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertContains(response, "Bedankt")

    def test_confirmation_contact_from_tenant(self) -> None:
        """Confirmation page contact info comes from Tenant fields."""
        self.tenant.company_phone = "06-12345678"
        self.tenant.notification_email = "info@koekenhuis.example"
        self.tenant.save()

        response = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.context["bakery_phone"], "06-12345678")
        self.assertEqual(response.context["bakery_email"], "info@koekenhuis.example")
        self.assertContains(response, "06-12345678")
        self.assertContains(response, "info@koekenhuis.example")

    def test_confirmation_hides_contact_when_empty(self) -> None:
        """Contact block is hidden when tenant has no phone/email."""
        self.tenant.company_phone = ""
        self.tenant.notification_email = ""
        self.tenant.save()

        response = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.context["bakery_phone"], "")
        self.assertEqual(response.context["bakery_email"], "")
        self.assertNotContains(response, "Vragen over je bestelling?")


@override_settings(ALLOWED_HOSTS=["*"])
class PaymentFailedPageTest(TestCase):
    """Test the payment failed page (E8).

    De order staat hier op "failed" met een mislukte betaling: dat is de staat
    waar deze pagina over gaat. Stond eerder op "processing", maar zo'n order
    heeft niets meer te betalen en wordt nu doorgestuurd naar de bevestiging,
    net als de retry-knop zelf al deed. De pagina en de knop mogen niet uit
    elkaar lopen.
    """

    def setUp(self) -> None:
        """Create a tenant, customer, and order."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            id=1,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="failed",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.plain_token = self.order.set_tracking_token()
        self.order.save()
        Payment.objects.create(order=self.order, amount=Decimal("25.00"), status="failed")

    def test_payment_failed_page_renders(self) -> None:
        """Payment failed page should render successfully."""
        response = self.client.get(
            f"/betaling/mislukt/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 200)

    def test_payment_failed_page_shows_order_number(self) -> None:
        """Payment failed page should show order number."""
        assert self.order.order_number is not None
        response = self.client.get(
            f"/betaling/mislukt/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertContains(response, self.order.order_number)

    def test_payment_failed_page_has_retry_button(self) -> None:
        """Payment failed page should have retry button."""
        response = self.client.get(
            f"/betaling/mislukt/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertContains(response, "Opnieuw betalen")


@override_settings(ALLOWED_HOSTS=["*"])
class TrackingTokenURLTests(TestCase):
    """Test that customer-facing URLs use tracking_token, not order_number."""

    def setUp(self) -> None:
        """Create a tenant, customer, and order with tracking token."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            id=1,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.plain_token = self.order.set_tracking_token()
        self.order.save()

    def test_confirmation_with_valid_token_returns_200(self) -> None:
        """Confirmation page with valid tracking token returns 200."""
        response = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 200)

    def test_confirmation_with_order_number_returns_404(self) -> None:
        """Confirmation page with order_number instead of token returns 404."""
        response = self.client.get(
            f"/bevestiging/{self.order.order_number}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 404)

    def test_payment_retry_with_valid_token_post(self) -> None:
        """Payment retry POST met geldig token levert de doorstuurpagina op.

        Geen 302 naar Mollie: de CSP (form-action 'self') weigert een redirect
        naar een externe host na een formulier-submit stil, dus de klant zag een
        knop die niets deed. De view rendert nu een doorstuurpagina op de eigen
        host met de checkout-URL erin.
        """
        self.order.status = "failed"
        self.order.save()
        with mock.patch("shop.views.status.PaymentService") as mock_svc:
            mock_svc.return_value.create_payment.return_value = (
                mock.MagicMock(),
                "https://mollie.test/checkout",
            )
            response = self.client.post(
                f"/betaling/opnieuw/{self.plain_token}/",
                HTTP_HOST="koekenhuis.example",
            )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/payment_redirect.html")
        self.assertContains(response, "https://mollie.test/checkout")

    def test_payment_retry_with_random_uuid_returns_404(self) -> None:
        """Payment retry POST with unknown UUID returns 404."""
        import uuid

        response = self.client.post(
            f"/betaling/opnieuw/{uuid.uuid4()}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 404)

    def test_payment_return_redirects_to_confirmation_with_token(self) -> None:
        """payment_return redirects to confirmation using tracking_token."""
        Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_test_paid",
            amount=Decimal("25.00"),
            status="paid",
        )
        response = self.client.get(
            f"/betaling/terug/{self.plain_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn(self.plain_token, response.url)  # type: ignore[attr-defined]
        self.assertIn("bevestiging", response.url)  # type: ignore[attr-defined]


@override_settings(ALLOWED_HOSTS=["*"])
class OrderStatusPageTest(TestCase):
    """Test the order status page (E9)."""

    def setUp(self) -> None:
        """Create a tenant, customer, and order with tracking token."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            id=1,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.tracking_token = self.order.set_tracking_token()
        self.order.save()

    def test_order_status_page_renders(self) -> None:
        """Order status page should render successfully."""
        response = self.client.get(
            f"/bestelling/{self.tracking_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 200)

    def test_order_status_page_has_noindex(self) -> None:
        """Order status page should have noindex meta tag."""
        response = self.client.get(
            f"/bestelling/{self.tracking_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertContains(response, "noindex")

    def test_order_status_page_fetches_api(self) -> None:
        """Order status page should fetch from API."""
        response = self.client.get(
            f"/bestelling/{self.tracking_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertContains(response, f"/api/orders/{self.tracking_token}/status/")

    def test_order_status_invalid_token_404(self) -> None:
        """Invalid tracking token should return 404."""
        response = self.client.get(
            "/bestelling/invalid-token-12345/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 404)

    def test_order_status_page_has_no_cache_headers(self) -> None:
        """Order status page should have anti-cache headers for Cloudflare."""
        response = self.client.get(
            f"/bestelling/{self.tracking_token}/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response["Cache-Control"], "no-store, no-cache, must-revalidate")

    def test_order_status_api_reflects_status_change(self) -> None:
        """API returns updated status after transition via OrderStatusService."""
        from orders.services.order_status import OrderStatusService

        # Initial status via API
        response = self.client.get(
            f"/api/orders/{self.tracking_token}/status/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "processing")

        # Transition to ready_pickup
        svc = OrderStatusService()
        svc.transition(self.order, "ready_pickup")

        # API should now return the new status
        response = self.client.get(
            f"/api/orders/{self.tracking_token}/status/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ready_pickup")

    def test_order_status_api_has_no_cache_headers(self) -> None:
        """Order status API should have anti-cache headers for Cloudflare."""
        response = self.client.get(
            f"/api/orders/{self.tracking_token}/status/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response["Cache-Control"], "no-store, no-cache, must-revalidate")


@override_settings(ALLOWED_HOSTS=["*"], DEBUG=False)
class Custom404PageTest(TestCase):
    """Test custom 404 error page."""

    def setUp(self) -> None:
        """Create tenant for tests."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )
        # Create some products with retail prices
        self.product1 = Product.objects.create(name="Croissant", is_active=True, tenant=self.tenant)
        _make_retail_price(self.tenant, self.product1)
        self.product2 = Product.objects.create(name="Broodje", is_active=True, tenant=self.tenant)
        _make_retail_price(self.tenant, self.product2)

    def test_404_returns_status_404(self) -> None:
        """404 page should return status code 404."""
        response = self.client.get(
            "/deze-pagina-bestaat-niet/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 404)

    def test_404_contains_products(self) -> None:
        """404 page should show products."""
        response = self.client.get(
            "/deze-pagina-bestaat-niet/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 404)
        # Should contain one of the products
        self.assertTrue(b"Croissant" in response.content or b"Broodje" in response.content)

    def test_404_price_incl_vat_like_homepage(self) -> None:
        """Prijs op de 404 is incl. btw, net als de homepage (E2E 13 okt: 4,13 i.p.v. 4,50)."""
        from products.models import VatCategory

        vat_low = VatCategory.objects.create(
            tenant=self.tenant, name="Laag", slug="laag", rate=Decimal("0.09")
        )
        Product.objects.filter(tenant=self.tenant).update(is_active=False)
        product = Product.objects.create(
            name="Baguette", is_active=True, vat_category=vat_low, tenant=self.tenant
        )
        price = _make_retail_price(self.tenant, product)
        price.price = Decimal("4.13")
        price.save(update_fields=["price"])
        response = self.client.get("/onbekend/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "4,50", status_code=404)
        self.assertNotContains(response, "4,13", status_code=404)

    def test_404_contains_error_message(self) -> None:
        """404 page should contain error message."""
        response = self.client.get(
            "/niet-gevonden/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Oeps", status_code=404)

    def test_404_contains_link_to_products(self) -> None:
        """404 page should link to products page."""
        response = self.client.get(
            "/onbekend/",
            HTTP_HOST="koekenhuis.example",
        )
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "/assortiment/", status_code=404)


@override_settings(ALLOWED_HOSTS=["*"])
class LegalPagesTest(TestCase):
    """Test legal pages (privacy, voorwaarden, cookies)."""

    def setUp(self) -> None:
        """Create tenant for tests."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
            domain_verified=True,  # live shop op eigen domein -> indexeerbaar
        )

    def test_privacy_page_renders(self) -> None:
        """Privacy page should render successfully."""
        response = self.client.get("/privacy/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)

    def test_privacy_page_has_title(self) -> None:
        """Privacy page should have correct title."""
        response = self.client.get("/privacy/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Privacyverklaring")

    def test_privacy_page_has_default_content(self) -> None:
        """Privacy page should show default content when BrandKit is empty."""
        response = self.client.get("/privacy/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "persoonsgegevens")

    def test_terms_page_renders(self) -> None:
        """Terms page should render successfully."""
        response = self.client.get("/voorwaarden/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)

    def test_terms_page_has_title(self) -> None:
        """Terms page should have correct title."""
        response = self.client.get("/voorwaarden/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Algemene Voorwaarden")

    def test_terms_page_has_default_content(self) -> None:
        """Terms page should show default content when BrandKit is empty."""
        response = self.client.get("/voorwaarden/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Artikel")

    def test_cookies_page_renders(self) -> None:
        """Cookies page should render successfully."""
        response = self.client.get("/cookies/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)

    def test_cookies_page_has_title(self) -> None:
        """Cookies page should have correct title."""
        response = self.client.get("/cookies/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Cookiebeleid")

    def test_cookies_page_has_default_content(self) -> None:
        """Cookies page should show default content when BrandKit is empty."""
        response = self.client.get("/cookies/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "cookies")

    def test_legal_pages_are_indexable(self) -> None:
        """Legal pages should be indexable (no noindex)."""
        for url in ["/privacy/", "/voorwaarden/", "/cookies/"]:
            response = self.client.get(url, HTTP_HOST="koekenhuis.example")
            self.assertNotContains(response, "noindex")

    def test_legal_pages_have_back_link(self) -> None:
        """Legal pages should link back to home."""
        for url in ["/privacy/", "/voorwaarden/", "/cookies/"]:
            response = self.client.get(url, HTTP_HOST="koekenhuis.example")
            self.assertContains(response, "Terug naar de winkel")
            self.assertContains(response, 'href="/"')

    def test_legal_pages_use_custom_content(self) -> None:
        """Legal pages should use the tenant's Juridisch-tab content when set."""
        from django.core.cache import cache

        cache.clear()

        self.tenant.legal_privacy_title = "Onze privacy"
        self.tenant.legal_privacy_content = "Aangepaste privacytekst voor test"
        self.tenant.save(update_fields=["legal_privacy_title", "legal_privacy_content"])

        response = self.client.get("/privacy/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Aangepaste privacytekst voor test")
        self.assertContains(response, "Onze privacy")

    def test_footer_links_to_legal_pages(self) -> None:
        """Footer should link to legal pages."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "/privacy/")
        self.assertContains(response, "/voorwaarden/")
        self.assertContains(response, "/cookies/")

    @override_settings(TURNSTILE_SITE_KEY="test-key")
    def test_privacy_page_shows_turnstile_notice_when_active(self) -> None:
        """Privacy page must reference the Cloudflare Turnstile Privacy Addendum."""
        response = self.client.get("/privacy/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Cloudflare Turnstile Privacy Addendum")
        self.assertContains(response, "https://www.cloudflare.com/turnstile-privacy-policy/")

    @override_settings(TURNSTILE_SITE_KEY="")
    def test_privacy_page_hides_turnstile_notice_when_inactive(self) -> None:
        """No Turnstile notice when the site-key is not configured."""
        response = self.client.get("/privacy/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "Cloudflare Turnstile Privacy Addendum")

    @override_settings(TURNSTILE_SITE_KEY="test-key")
    def test_turnstile_notice_only_on_privacy_page(self) -> None:
        """The notice belongs to privacy only, not terms or cookies."""
        for url in ["/voorwaarden/", "/cookies/"]:
            response = self.client.get(url, HTTP_HOST="koekenhuis.example")
            self.assertNotContains(response, "Cloudflare Turnstile Privacy Addendum")


@override_settings(ALLOWED_HOSTS=["*"])
class CookieBannerTest(TestCase):
    """Test cookie banner inclusion."""

    def setUp(self) -> None:
        """Create tenant for tests."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )

    def test_cookie_banner_on_homepage(self) -> None:
        """Homepage should include cookie banner."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "cookie-banner")

    def test_cookie_banner_on_products(self) -> None:
        """Products page should include cookie banner."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "cookie-banner")

    def test_cookie_banner_has_text(self) -> None:
        """Cookie banner should have informative text."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "functionele cookies")

    def test_cookie_banner_links_to_cookies_page(self) -> None:
        """Cookie banner should link to cookies page."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "/cookies/")
        self.assertContains(response, "Meer informatie")

    def test_cookie_banner_has_close_button(self) -> None:
        """Cookie banner should have close button."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "cookie-banner-close")

    def test_cookie_banner_uses_localstorage(self) -> None:
        """Cookie banner should use localStorage for dismissal."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "cookie_banner_dismissed")


@override_settings(ALLOWED_HOSTS=["*"])
class AboutPageTest(TestCase):
    """Test the about page (over ons)."""

    def setUp(self) -> None:
        """Create tenant for tests."""
        from branding.models import BrandKit

        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )
        self.brandkit = BrandKit.load(self.tenant)

    def test_about_page_renders_with_text(self) -> None:
        """About page should render successfully when about_text is set."""
        from django.core.cache import cache

        cache.clear()
        self.brandkit.about_text = "Wij zijn een ambachtelijke bakkerij."
        self.brandkit.save()

        response = self.client.get("/over-ons/", HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 200)

    def test_about_page_contains_text(self) -> None:
        """About page should display the about_text."""
        from django.core.cache import cache

        cache.clear()
        self.brandkit.about_text = "Onze bakkerij bestaat al sinds 1950."
        self.brandkit.save()

        response = self.client.get("/over-ons/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Onze bakkerij bestaat al sinds 1950")

    def test_about_page_has_title(self) -> None:
        """About page should have correct title."""
        from django.core.cache import cache

        cache.clear()
        self.brandkit.about_text = "Test verhaal"
        self.brandkit.save()

        response = self.client.get("/over-ons/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Over ons")

    def test_about_page_has_back_link(self) -> None:
        """About page should link back to home."""
        from django.core.cache import cache

        cache.clear()
        self.brandkit.about_text = "Test verhaal"
        self.brandkit.save()

        response = self.client.get("/over-ons/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "Terug naar de winkel")

    def test_about_link_shown_in_nav_when_text_set(self) -> None:
        """Nav should show 'Over ons' link when about_text is set."""
        from django.core.cache import cache

        cache.clear()
        self.brandkit.about_text = "Ons verhaal"
        self.brandkit.save()

        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "/over-ons/")

    def test_about_link_hidden_in_nav_when_text_empty(self) -> None:
        """Nav should NOT show 'Over ons' link when about_text is empty."""
        from django.core.cache import cache

        cache.clear()
        self.brandkit.about_text = ""
        self.brandkit.save()

        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "/over-ons/")

    def test_about_link_in_footer_when_text_set(self) -> None:
        """Footer should show 'Over ons' link when about_text is set."""
        from django.core.cache import cache

        cache.clear()
        self.brandkit.about_text = "Ons verhaal"
        self.brandkit.save()

        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'href="/over-ons/"')


@override_settings(ALLOWED_HOSTS=["*"])
class AccessibilityTest(TestCase):
    """Test core accessibility features."""

    def setUp(self) -> None:
        """Create tenant for tests."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )

    def test_skip_link_present(self) -> None:
        """Page should have skip-to-content link."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "skip-link")
        self.assertContains(response, 'href="#main"')

    def test_main_has_id(self) -> None:
        """Main element should have id for skip link target."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'id="main"')

    def test_cart_badge_has_aria_live(self) -> None:
        """Cart badge should have aria-live for screen readers."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'aria-live="polite"')

    def test_products_page_has_tablist(self) -> None:
        """Products page should have category tabs with role tablist."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'role="tablist"')
        self.assertContains(response, 'role="tab"')

    def test_products_page_has_dialog(self) -> None:
        """Products page should have detail panel with role dialog."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'role="dialog"')
        self.assertContains(response, 'aria-modal="true"')


@override_settings(ALLOWED_HOSTS=["*"])
class CartVisibilityTest(TestCase):
    """Mandje is alleen zichtbaar op de winkelpagina's.

    Waarheids-contract: de mandje-knop in de header en de mandje-zijbalk horen
    op assortiment, productdetail en afrekenen. Overal anders (homepage,
    bestel-startpagina, orderstatus, accountpagina's) hoort geen mandje: een
    oud mandje uit localStorage leidde daar tot verwarring bij klanten.
    Bare TestCase omdat host-based tenant-routing een tenant met eigen domain
    vereist, net als de omliggende webshop-tests in dit bestand.
    """

    def setUp(self) -> None:
        """Create tenant for tests."""
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
        )

    def test_cart_button_on_products_page(self) -> None:
        """Assortiment toont de mandje-knop in de header."""
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'class="cart-btn"')

    def test_cart_button_on_checkout_page(self) -> None:
        """Afrekenen toont de mandje-knop in de header."""
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'class="cart-btn"')

    def test_no_cart_on_homepage(self) -> None:
        """Homepage toont geen mandje-knop en geen mandje-zijbalk."""
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, 'class="cart-btn"')
        self.assertNotContains(response, 'class="page-sidebar cart-sidebar"')

    def test_no_cart_on_order_landing(self) -> None:
        """Bestel-startpagina (datum/locatie kiezen) toont geen mandje."""
        response = self.client.get("/bestellen/start/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, 'class="cart-btn"')
        self.assertNotContains(response, 'class="page-sidebar cart-sidebar"')


class Custom404TenantIsolationTest(TestCase):
    """Test that custom 404 page does not leak cross-tenant data."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            name="Test Bakery",
            slug="test-bakery",
            domain="koekenhuis.example",
        )
        self.product = Product.objects.create(
            name="Croissant",
            is_active=True,
            tenant=self.tenant,
        )
        _make_retail_price(self.tenant, self.product)

    def test_404_without_tenant_shows_no_products(self) -> None:
        """Custom 404 page without tenant context shows empty product list."""
        from django.http import HttpResponse
        from django.test import RequestFactory

        from shop.views.errors import custom_404

        request = RequestFactory().get("/does-not-exist/")
        # No tenant attribute set — simulates request without host match
        with mock.patch("shop.views.errors.render") as mock_render:
            mock_render.return_value = HttpResponse(status=404)
            custom_404(request)
            context = mock_render.call_args[0][2]
            self.assertEqual(context["products"], [])

    def test_404_with_tenant_shows_tenant_products(self) -> None:
        """Custom 404 page with tenant context shows that tenant's products."""
        from django.http import HttpResponse
        from django.test import RequestFactory

        from shop.views.errors import custom_404

        request = RequestFactory().get("/does-not-exist/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        with mock.patch("shop.views.errors.render") as mock_render:
            mock_render.return_value = HttpResponse(status=404)
            custom_404(request)
            context = mock_render.call_args[0][2]
            self.assertGreater(len(context["products"]), 0)
