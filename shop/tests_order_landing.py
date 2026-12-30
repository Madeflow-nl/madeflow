"""Tests for the order landing page view."""

from __future__ import annotations

from io import BytesIO

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponse
from django.test import Client, override_settings
from PIL import Image

from accounts.models import CustomerAccount
from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from core.test_utils import TempMediaMixin
from customers.models import Customer
from orders.models import PickupLocation
from products.models import PriceCategory

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(ALLOWED_HOSTS=["*"])
class OrderLandingTests(MadeFlowTestCase):
    """GET /bestellen/start/ — date & location picker."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel Centrum",
            is_active=True,
            open_days=[1, 2, 3, 4, 5],
        )

    def _get(self) -> HttpResponse:
        return self.client.get("/bestellen/start/", HTTP_HOST=SHOP_DOMAIN)  # type: ignore[return-value]

    def test_renders_200(self) -> None:
        resp = self._get()
        self.assertEqual(resp.status_code, 200)

    def test_uses_order_landing_template(self) -> None:
        resp = self._get()
        self.assertTemplateUsed(resp, "webshop/order_landing.html")

    def test_context_has_pickup_locations(self) -> None:
        resp = self._get()
        self.assertIn("pickup_locations", resp.context)  # type: ignore[attr-defined]
        self.assertEqual(resp.context["pickup_locations"].count(), 1)  # type: ignore[attr-defined]

    def test_inactive_location_excluded(self) -> None:
        self.location.is_active = False
        self.location.save(update_fields=["is_active"])
        resp = self._get()
        self.assertEqual(resp.context["pickup_locations"].count(), 0)  # type: ignore[attr-defined]

    def test_no_locations_still_renders(self) -> None:
        PickupLocation.objects.filter(tenant=self.tenant).delete()
        resp = self._get()
        self.assertEqual(resp.status_code, 200)

    def test_multiple_locations_ordered_by_name(self) -> None:
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Afhaal Markt",
            is_active=True,
            open_days=[6],
        )
        resp = self._get()
        names = list(resp.context["pickup_locations"].values_list("name", flat=True))  # type: ignore[attr-defined]
        self.assertEqual(names, ["Afhaal Markt", "Winkel Centrum"])


@override_settings(ALLOWED_HOSTS=["*"])
class OrderLandingWelcomeImageTests(TempMediaMixin, MadeFlowTestCase):
    """Test welcome_image / about_image fallback on bestelstart page."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            is_active=True,
            open_days=[1, 2, 3, 4, 5],
        )
        self.brandkit = BrandKit.load(self.tenant)

    @staticmethod
    def _make_image() -> SimpleUploadedFile:
        buf = BytesIO()
        Image.new("RGB", (100, 100), color="red").save(buf, format="JPEG")
        buf.seek(0)
        return SimpleUploadedFile("photo.jpg", buf.read(), content_type="image/jpeg")

    def _get(self) -> HttpResponse:
        return self.client.get("/bestellen/start/", HTTP_HOST=SHOP_DOMAIN)  # type: ignore[return-value]

    def test_shows_welcome_image_when_set(self) -> None:
        """Bestelstart shows welcome_image when it is set."""
        self.brandkit.welcome_image.save("w.jpg", self._make_image(), save=False)
        self.brandkit.save()
        resp = self._get()
        self.assertContains(resp, self.brandkit.welcome_image.url)

    def test_falls_back_to_about_image(self) -> None:
        """Bestelstart shows about_image when welcome_image is empty."""
        self.brandkit.welcome_image = None
        self.brandkit.about_image.save("a.jpg", self._make_image(), save=False)
        self.brandkit.save()
        resp = self._get()
        self.assertContains(resp, self.brandkit.about_image.url)

    def test_no_image_when_both_empty(self) -> None:
        """Bestelstart shows no photo when both images are empty."""
        self.brandkit.welcome_image = None
        self.brandkit.about_image = None
        self.brandkit.save()
        resp = self._get()
        self.assertNotContains(resp, "welcome-photo")


@override_settings(ALLOWED_HOSTS=["*"])
class AdaptiveOrderLandingTests(MadeFlowTestCase):
    """Tests for adaptive order landing per customer type."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(update_fields=["domain", "fulfilment_mode"])

        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel Centrum",
            is_active=True,
            open_days=[1, 2, 3, 4, 5],
        )

        # Wholesale price category
        self.wholesale_category = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Wholesale",
            slug="wholesale",
            display_incl_vat=False,
            fulfilment_mode="pickup_and_delivery",
        )

        # Retail customer + account
        self.retail_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Pieter Bakker",
            email="pieter@example.com",
            price_category=self.price_category,
        )
        self.retail_user = User.objects.create_user(
            username="pieter@example.com", email="pieter@example.com", password="testpass123"
        )
        self.retail_account = CustomerAccount.objects.create(
            user=self.retail_user,
            customer=self.retail_customer,
            tenant=self.tenant,
            is_active=True,
        )

        # Wholesale customer + account
        self.wholesale_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Hotel De Gouden Leeuw",
            email="inkoop@goudeleeuw.example",
            price_category=self.wholesale_category,
        )
        self.wholesale_user = User.objects.create_user(
            username="inkoop@goudeleeuw.example",
            email="inkoop@goudeleeuw.example",
            password="testpass123",
        )
        self.wholesale_account = CustomerAccount.objects.create(
            user=self.wholesale_user,
            customer=self.wholesale_customer,
            tenant=self.tenant,
            is_active=True,
        )

        # Anonymous client (not logged in)
        self.anon_client = Client()

    def _get(self, client: Client | None = None) -> HttpResponse:
        c = client or self.anon_client
        return c.get("/bestellen/start/", HTTP_HOST=SHOP_DOMAIN)  # type: ignore[return-value]

    def _login_client(self, email: str) -> Client:
        c = Client()
        c.login(username=email, password="testpass123")
        return c

    # --- View context tests ---

    def test_anonymous_user_gets_anonymous_type(self) -> None:
        resp = self._get()
        self.assertEqual(resp.context["customer_type"], "anonymous")  # type: ignore[attr-defined]

    def test_retail_account_gets_retail_type(self) -> None:
        resp = self._get(self._login_client("pieter@example.com"))
        self.assertEqual(resp.context["customer_type"], "retail")  # type: ignore[attr-defined]

    def test_retail_account_has_first_name(self) -> None:
        resp = self._get(self._login_client("pieter@example.com"))
        self.assertEqual(resp.context["customer_first_name"], "Pieter")  # type: ignore[attr-defined]

    def test_business_account_gets_business_type(self) -> None:
        resp = self._get(self._login_client("inkoop@goudeleeuw.example"))
        self.assertEqual(resp.context["customer_type"], "business")  # type: ignore[attr-defined]

    def test_business_account_has_first_name(self) -> None:
        resp = self._get(self._login_client("inkoop@goudeleeuw.example"))
        self.assertEqual(resp.context["customer_first_name"], "Hotel")  # type: ignore[attr-defined]

    def test_anonymous_user_is_not_authenticated(self) -> None:
        resp = self._get()
        self.assertFalse(resp.context["is_authenticated"])  # type: ignore[attr-defined]

    def test_logged_in_user_is_authenticated(self) -> None:
        resp = self._get(self._login_client("pieter@example.com"))
        self.assertTrue(resp.context["is_authenticated"])  # type: ignore[attr-defined]

    # --- Template rendering tests ---

    def test_anonymous_sees_login_link(self) -> None:
        resp = self._get()
        self.assertContains(resp, 'class="welcome-login-link"')

    def test_logged_in_hides_login_link(self) -> None:
        resp = self._get(self._login_client("pieter@example.com"))
        self.assertNotContains(resp, 'class="welcome-login-link"')

    def test_anonymous_sees_location_picker(self) -> None:
        resp = self._get()
        self.assertContains(resp, "location-tiles")

    def test_retail_sees_location_picker(self) -> None:
        resp = self._get(self._login_client("pieter@example.com"))
        self.assertContains(resp, "location-tiles")

    def test_business_hides_location_picker(self) -> None:
        resp = self._get(self._login_client("inkoop@goudeleeuw.example"))
        self.assertNotContains(resp, "location-tiles")

    def test_retail_sees_personal_greeting(self) -> None:
        resp = self._get(self._login_client("pieter@example.com"))
        self.assertContains(resp, "Pieter")

    def test_business_sees_personal_greeting(self) -> None:
        resp = self._get(self._login_client("inkoop@goudeleeuw.example"))
        self.assertContains(resp, "Hotel")

    # --- Login redirect test ---

    def test_login_redirects_back_to_order_landing(self) -> None:
        from unittest.mock import patch

        with patch("accounts.views.shop_auth.verify_turnstile", return_value=True):
            resp = self.anon_client.post(
                "/account/login/?next=/bestellen/start/",
                {
                    "email": "pieter@example.com",
                    "password": "testpass123",
                    "next": "/bestellen/start/",
                },
                HTTP_HOST=SHOP_DOMAIN,
            )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, "/bestellen/start/")  # type: ignore[attr-defined]

    def test_voornaam_met_quote_blijft_js_string(self) -> None:
        """Een ' in de naam sluit de JS-string in x-data niet af (escapejs, niet alleen HTML-escape)."""
        self.retail_customer.name = "x');alert(1);(' Jansen"
        self.retail_customer.save(update_fields=["name"])
        resp = self._get(self._login_client("pieter@example.com"))
        self.assertContains(
            resp, "x-data=\"orderLanding('retail', 'x\\u0027)\\u003Balert(1)\\u003B(\\u0027')\""
        )
        self.assertNotContains(resp, "&#x27;);alert(1)")
