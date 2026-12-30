"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from announcements.models import Announcement
from api.serializers.webshop_dates import ProductsQuerySerializer
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation
from products.models import (
    PriceCategory,
    Product,
    ProductPrice,
    VatCategory,
)

SHOP_DOMAIN = "testbakkerij.nl"


class AvailableDatesEndpointTest(TestCase):
    """Tests for the available-dates endpoint."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)

    def test_available_dates_returns_200(self) -> None:
        """GET /api/available-dates/ returns 200."""
        response = self.client.get("/api/available-dates/")
        self.assertEqual(response.status_code, 200)

    def test_available_dates_response_format(self) -> None:
        """Response is a list with date and day keys."""
        response = self.client.get("/api/available-dates/")
        data = response.json()

        self.assertIsInstance(data, list)
        self.assertGreater(len(data), 0)

        # Check first item has expected keys
        first = data[0]
        self.assertIn("date", first)
        self.assertIn("day", first)

        # Check date format (ISO format: YYYY-MM-DD)
        self.assertRegex(first["date"], r"^\d{4}-\d{2}-\d{2}$")

        # Check day is a valid English day name
        valid_days = [
            "Monday",
            "Tuesday",
            "Wednesday",
            "Thursday",
            "Friday",
            "Saturday",
            "Sunday",
        ]
        self.assertIn(first["day"], valid_days)

    def test_available_dates_returns_90_dates_by_default(self) -> None:
        """Default response contains 90 dates."""
        response = self.client.get("/api/available-dates/")
        data = response.json()
        self.assertEqual(len(data), 90)

    def test_available_dates_without_location_param(self) -> None:
        """Without location param, returns 90 dates (backwards compatible)."""
        response = self.client.get("/api/available-dates/")
        data = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(data), 90)

    def test_available_dates_with_location_filters_days(self) -> None:
        """With location param, filters on location's open_days."""
        # Create a location that's only open on Saturdays
        location = PickupLocation.objects.create(
            name="Saturday Only",
            type="market",
            is_active=True,
            open_days=[6],  # Saturday
            tenant=self.tenant,
        )

        response = self.client.get(f"/api/available-dates/?location={location.id}")
        data = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertGreater(len(data), 0)
        # All returned dates should be Saturdays
        for item in data:
            d = date.fromisoformat(item["date"])
            self.assertEqual(d.isoweekday(), 6)

    def test_available_dates_with_invalid_location(self) -> None:
        """With invalid location param, returns all dates (no error)."""
        response = self.client.get("/api/available-dates/?location=99999")
        data = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(data), 90)


class ProductDateFilterTest(TestCase):
    """Tests for ?date= parameter on /api/products/."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.retail = PriceCategory.objects.get(slug="retail")
        self.always = Product.objects.create(name="Altijd", sku="AD-001", tenant=self.tenant)
        ProductPrice.objects.create(
            product=self.always, category=self.retail, price=Decimal("3.00")
        )
        self.wed_sat = Product.objects.create(
            name="WoZa", sku="WZ-001", tenant=self.tenant, available_days=[3, 6]
        )
        ProductPrice.objects.create(
            product=self.wed_sat, category=self.retail, price=Decimal("4.00")
        )

    def test_no_date_all_available(self) -> None:
        """Without ?date=, all products have is_available=True."""
        data = self.client.get("/api/products/").json()
        for p in data:
            self.assertTrue(p["is_available"], f"{p['name']} should be available")

    def test_date_wednesday_marks_availability(self) -> None:
        """?date=2026-04-01 (Wednesday): WoZa available, Altijd available."""
        data = self.client.get("/api/products/?date=2026-04-01").json()
        always_data = next(p for p in data if p["id"] == self.always.pk)
        wed_sat_data = next(p for p in data if p["id"] == self.wed_sat.pk)
        self.assertTrue(always_data["is_available"])
        self.assertTrue(wed_sat_data["is_available"])

    def test_date_tuesday_marks_unavailable(self) -> None:
        """?date=2026-04-07 (Tuesday): WoZa NOT available."""
        data = self.client.get("/api/products/?date=2026-04-07").json()
        wed_sat_data = next(p for p in data if p["id"] == self.wed_sat.pk)
        self.assertFalse(wed_sat_data["is_available"])

    def test_invalid_date_all_available(self) -> None:
        """?date=invalid: graceful fallback, all available."""
        data = self.client.get("/api/products/?date=invalid").json()
        for p in data:
            self.assertTrue(p["is_available"])

    def test_available_days_in_response(self) -> None:
        """Response includes available_days field."""
        data = self.client.get("/api/products/").json()
        wed_sat_data = next(p for p in data if p["id"] == self.wed_sat.pk)
        self.assertEqual(wed_sat_data["available_days"], [3, 6])


@override_settings(ALLOWED_HOSTS=["*"])
class AvailableDatesAPITests(MadeFlowTestCase):
    """GET /api/available-dates/ — returns JSON list of available pickup dates."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            is_active=True,
            open_days=[1, 2, 3, 4, 5],  # ma-vr
        )
        self.api = APIClient()

    def _get(self, **params: str) -> Response:
        return self.api.get("/api/available-dates/", params, HTTP_HOST=SHOP_DOMAIN)

    def test_returns_200_with_list(self) -> None:
        resp = self._get()
        self.assertEqual(resp.status_code, 200)
        self.assertIsInstance(resp.data, list)

    def test_dates_are_iso_format(self) -> None:
        resp = self._get()
        for item in resp.data:  # Should be YYYY-MM-DD
            self.assertRegex(item["date"], r"^\d{4}-\d{2}-\d{2}$")

    def test_each_item_has_day_name(self) -> None:
        resp = self._get()
        for item in resp.data:
            self.assertIn("day", item)
            self.assertIsInstance(item["day"], str)

    def test_filters_by_location(self) -> None:
        # Saturday-only location
        sat_loc = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt",
            is_active=True,
            open_days=[6],  # zaterdag
        )
        resp = self._get(location=str(sat_loc.pk))
        days = {item["day"] for item in resp.data}
        self.assertTrue(
            all(d == "Saturday" for d in days),
            f"Expected only Saturdays, got: {days}",
        )

    def test_invalid_location_returns_all_days(self) -> None:
        resp = self._get(location="999999")
        # Should still return dates (falls back to union of all locations)
        self.assertEqual(resp.status_code, 200)

    def test_blocking_closure_returns_empty(self) -> None:
        # Read-side flip: niet meer tenant.vacation_mode, maar een blokkerende mededeling.
        today = timezone.localdate()
        Announcement.objects.create(
            tenant=self.tenant,
            title="Dicht",
            body="Gesloten",
            start_date=today,
            end_date=today + timedelta(days=200),
            blocks_orders=True,
        )
        resp = self._get()
        self.assertEqual(resp.data, [])

    def test_with_closed_returns_object_with_closed_dates(self) -> None:
        # Opt-in object-vorm voor de datumpickers die gesloten dagen rood tonen.
        today = timezone.localdate()
        closed_day = today + timedelta(days=10)
        Announcement.objects.create(
            tenant=self.tenant,
            title="Dicht",
            body="Wij zijn dicht.",
            start_date=closed_day,
            end_date=closed_day,
            blocks_orders=True,
        )
        resp = self.api.get("/api/available-dates/", {"with_closed": "1"}, HTTP_HOST=SHOP_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        self.assertIn("available_dates", resp.data)
        closed = {c["date"]: c["reason"] for c in resp.data["closed_dates"]}
        self.assertEqual(closed.get(closed_day.isoformat()), "Wij zijn dicht.")
        avail = {d["date"] for d in resp.data["available_dates"]}
        self.assertNotIn(closed_day.isoformat(), avail)

    def test_without_with_closed_stays_a_list(self) -> None:
        # Backward compatible: zonder param blijft het een platte lijst.
        resp = self._get()
        self.assertIsInstance(resp.data, list)


@override_settings(ROOT_URLCONF="shop.urls")
class ProductApiDateFilterTest(MadeFlowTestCase):
    """GET /api/products/?date=X correctly drives is_available."""

    def setUp(self) -> None:
        super().setUp()

        # Product available only on Wednesday (isoweekday=3)
        self.wednesday_product = Product.objects.create(
            tenant=self.tenant,
            name="Woensdagbrood",
            sku="WED-001",
            is_active=True,
            vat_category=self.vat_laag,
            available_days=[3],
        )
        ProductPrice.objects.create(
            product=self.wednesday_product,
            category=self.price_category,
            price=Decimal("4.00"),
            is_available=True,
        )

    def test_products_api_date_filter_marks_available(self) -> None:
        """Product with available_days=[3] is available on a Wednesday."""
        # 2026-04-01 is a Wednesday
        response = self.client.get("/api/products/?date=2026-04-01")
        data = response.json()
        product = next(p for p in data if p["id"] == self.wednesday_product.id)
        self.assertTrue(product["is_available"])

    def test_products_api_date_filter_marks_unavailable(self) -> None:
        """Product with available_days=[3] is unavailable on a Saturday."""
        # 2026-04-04 is a Saturday
        response = self.client.get("/api/products/?date=2026-04-04")
        data = response.json()
        product = next(p for p in data if p["id"] == self.wednesday_product.id)
        self.assertFalse(product["is_available"])

    def test_products_api_no_date_all_available(self) -> None:
        """Without date param, all products return is_available=True."""
        response = self.client.get("/api/products/")
        data = response.json()
        product = next(p for p in data if p["id"] == self.wednesday_product.id)
        self.assertTrue(product["is_available"])

    def test_products_api_invalid_date_graceful(self) -> None:
        """Invalid date param is ignored; all products return is_available=True."""
        response = self.client.get("/api/products/?date=nonsense")
        data = response.json()
        product = next(p for p in data if p["id"] == self.wednesday_product.id)
        self.assertTrue(product["is_available"])


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutConfigClosedDatesTests(MadeFlowTestCase):
    """checkout_config: closed_dates (incl. stille sluiting) + geen N+1 over sluitingen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            is_active=True,
            open_days=[],  # alle dagen open
        )
        self.api = APIClient()
        self.closed_day = timezone.localdate() + timedelta(days=10)

    def _config(self) -> Response:
        return self.api.get(
            "/api/checkout-config/",
            {"location": str(self.location.pk)},
            HTTP_HOST=SHOP_DOMAIN,
        )

    def test_closed_dates_contains_blocked_date_and_reason(self) -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="Kerst",
            body="Wij zijn gesloten met kerst.",
            start_date=self.closed_day,
            end_date=self.closed_day,
            blocks_orders=True,
            show_on_website=True,
        )

        resp = self._config()

        self.assertEqual(resp.status_code, 200)
        closed = {c["date"]: c["reason"] for c in resp.data["closed_dates"]}
        self.assertEqual(closed.get(self.closed_day.isoformat()), "Wij zijn gesloten met kerst.")
        available = {d["date"] for d in resp.data["available_dates"]}
        self.assertNotIn(self.closed_day.isoformat(), available)

    def test_closed_dates_includes_silent_closure(self) -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="Stil",
            body="",
            start_date=self.closed_day,
            end_date=self.closed_day,
            blocks_orders=True,
            show_on_website=False,
        )

        resp = self._config()

        closed = {c["date"]: c["reason"] for c in resp.data["closed_dates"]}
        self.assertEqual(closed.get(self.closed_day.isoformat()), "Gesloten")

    def test_no_nplus1_over_closures(self) -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="C1",
            body="x",
            start_date=self.closed_day,
            end_date=self.closed_day,
            blocks_orders=True,
        )
        self._config()  # warm-up (ContentType-cache e.d.)
        with CaptureQueriesContext(connection) as ctx_one:
            self._config()
        baseline = len(ctx_one.captured_queries)

        for offset in (12, 14, 16):
            Announcement.objects.create(
                tenant=self.tenant,
                title=f"C{offset}",
                body="x",
                start_date=timezone.localdate() + timedelta(days=offset),
                end_date=timezone.localdate() + timedelta(days=offset),
                blocks_orders=True,
            )
        with CaptureQueriesContext(connection) as ctx_more:
            self._config()

        # prefetch_related: meer sluitingen mogen het query-aantal niet verhogen (geen N+1).
        self.assertEqual(len(ctx_more.captured_queries), baseline)


@override_settings(ALLOWED_HOSTS=["*"])
class ProductAwareDatesTests(MadeFlowTestCase):
    """available_dates + checkout_config volgen de mandje-producten (#19)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            is_active=True,
            open_days=[],  # alle dagen open
        )
        self.api = APIClient()
        self.wed_fri = Product.objects.create(
            tenant=self.tenant,
            name="WoVr",
            is_active=True,
            vat_category=self.vat_laag,
            available_days=[3, 5],
        )
        self.saturday = Product.objects.create(
            tenant=self.tenant,
            name="Zaterdag",
            is_active=True,
            vat_category=self.vat_laag,
            available_days=[6],
        )

    def _dates(self, **params: str) -> Response:
        return self.api.get("/api/available-dates/", params, HTTP_HOST=SHOP_DOMAIN)

    def _config(self, **params: str) -> Response:
        return self.api.get("/api/checkout-config/", params, HTTP_HOST=SHOP_DOMAIN)

    def test_products_param_filters_available_dates(self) -> None:
        resp = self._dates(products=str(self.wed_fri.pk))
        self.assertEqual(resp.status_code, 200)
        days = {d["day"] for d in resp.data["available_dates"]}
        self.assertTrue(days)
        self.assertTrue(days <= {"Wednesday", "Friday"}, f"onverwachte dagen: {days}")

    def test_product_blocks_are_structured(self) -> None:
        resp = self._dates(products=str(self.wed_fri.pk))
        blocks = resp.data["product_blocks"]
        self.assertTrue(blocks, "verwacht geblokkeerde dagen voor een wo/vr-product")
        first = blocks[0]
        self.assertRegex(first["date"], r"^\d{4}-\d{2}-\d{2}$")
        block_product = first["products"][0]
        self.assertEqual(block_product["name"], "WoVr")
        self.assertEqual(block_product["available_days"], [3, 5])
        # Gestructureerd, geen voorgekookte zin.
        self.assertNotIn("reason", block_product)

    def test_cart_conflict_when_no_common_day(self) -> None:
        resp = self._dates(products=f"{self.wed_fri.pk},{self.saturday.pk}")
        self.assertEqual(resp.data["available_dates"], [])
        self.assertTrue(resp.data["cart_conflict"])
        conflicts = {c["product_id"]: c["conflicts"] for c in resp.data["cart_products"]}
        self.assertTrue(conflicts[self.wed_fri.pk])
        self.assertTrue(conflicts[self.saturday.pk])

    def test_no_conflict_keeps_cart_conflict_false(self) -> None:
        resp = self._dates(products=str(self.wed_fri.pk))
        self.assertFalse(resp.data["cart_conflict"])
        conflicts = {c["product_id"]: c["conflicts"] for c in resp.data["cart_products"]}
        self.assertFalse(conflicts[self.wed_fri.pk])

    def test_checkout_config_includes_product_fields(self) -> None:
        resp = self._config(products=str(self.wed_fri.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("product_blocks", resp.data)
        self.assertIn("cart_products", resp.data)
        self.assertIn("cart_conflict", resp.data)

    def test_available_dates_backward_compatible_without_products(self) -> None:
        # Zonder products-param: platte lijst, geen product-velden.
        resp = self._dates()
        self.assertIsInstance(resp.data, list)

    def test_checkout_config_backward_compatible_without_products(self) -> None:
        # Zonder products-param: exact de huidige respons, geen product-velden.
        resp = self._config()
        self.assertNotIn("product_blocks", resp.data)
        self.assertNotIn("cart_products", resp.data)
        self.assertNotIn("cart_conflict", resp.data)

    def test_unknown_and_nonnumeric_ids_are_ignored(self) -> None:
        # ?products=abc,,999999 -> geen 400/500, behandeld als lege kar.
        resp = self._dates(products="abc,,999999")
        self.assertEqual(resp.status_code, 200)
        self.assertIsInstance(resp.data, list)

    def test_other_tenant_product_not_counted(self) -> None:
        other = Tenant.objects.create(
            name="Ander", slug="ander", domain="ander.nl", domain_verified=True
        )
        other_vat = VatCategory.objects.get_or_create(
            tenant=other, slug="laag", defaults={"name": "Laag", "rate": "0.09"}
        )[0]
        foreign = Product.objects.create(
            tenant=other,
            name="Vreemd",
            is_active=True,
            vat_category=other_vat,
            available_days=[6],
        )
        # Vreemd product-id telt niet mee -> behandeld als lege kar (platte lijst).
        resp = self._dates(products=str(foreign.pk))
        self.assertIsInstance(resp.data, list)

    def test_no_nplus1_over_cart_products(self) -> None:
        parent = Product.objects.create(
            tenant=self.tenant,
            name="Parent",
            is_active=True,
            vat_category=self.vat_laag,
            available_days=[3, 5],
        )
        variants = [
            Product.objects.create(
                tenant=self.tenant,
                name=f"Variant {i}",
                is_active=True,
                vat_category=self.vat_laag,
                parent=parent,
            )
            for i in range(3)
        ]
        self._dates(products=str(variants[0].pk))  # warm-up
        with CaptureQueriesContext(connection) as ctx_one:
            self._dates(products=str(variants[0].pk))
        baseline = len(ctx_one.captured_queries)
        all_ids = ",".join(str(v.pk) for v in variants)
        with CaptureQueriesContext(connection) as ctx_more:
            self._dates(products=all_ids)
        # select_related("parent"): meer cart-producten mag het query-aantal niet verhogen.
        self.assertEqual(len(ctx_more.captured_queries), baseline)


class ProductsQuerySerializerTests(MadeFlowTestCase):
    """De products-param-serializer parset comma-separated ids lenient."""

    def test_valid_coerces_to_int_list(self) -> None:
        serializer = ProductsQuerySerializer(data={"products": "3,5"})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.cart_product_ids(), [3, 5])

    def test_nonnumeric_and_empty_entries_skipped(self) -> None:
        serializer = ProductsQuerySerializer(data={"products": "abc,,999"})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.cart_product_ids(), [999])

    def test_missing_param_is_empty_list(self) -> None:
        serializer = ProductsQuerySerializer(data={})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.cart_product_ids(), [])

    def test_date_is_parsed_when_given(self) -> None:
        serializer = ProductsQuerySerializer(data={"products": "3", "date": "2026-08-20"})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.requested_date(), date(2026, 8, 20))

    def test_date_is_optional(self) -> None:
        serializer = ProductsQuerySerializer(data={"products": "3"})
        self.assertTrue(serializer.is_valid())
        self.assertIsNone(serializer.requested_date())

    def test_unreadable_date_is_rejected(self) -> None:
        """Anders dan products is de datum niet lenient: fout in, fout terug."""
        serializer = ProductsQuerySerializer(data={"date": "gisteren"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("date", serializer.errors)


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutConfigShippingDiscountTest(MadeFlowTestCase):
    """COMMIT_4: verzendkosten in checkout-config volgen de verzend-korting-toggle."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.shipping = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP-1",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.shipping, category=self.price_category, price=Decimal("5.00")
        )
        self.api = APIClient()

    def _account(self, *, pct: Decimal, shipping: bool) -> CustomerAccount:
        user = User.objects.create_user(
            username="ship@test.com", email="ship@test.com", password="testpass123"
        )
        self.customer.email = "ship@test.com"
        self.customer.save(update_fields=["email"])
        return CustomerAccount.objects.create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            discount_percentage=pct,
            discount_includes_shipping=shipping,
        )

    def _shipping_price(self) -> str:
        resp = self.api.get("/api/checkout-config/", HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        return str(resp.json()["shipping_fee"]["price"])

    def test_shipping_discounted_when_toggle_on(self) -> None:
        account = self._account(pct=Decimal("10"), shipping=True)
        self.api.force_authenticate(user=account.user)
        # 5,00 excl -10% = 4,50 excl; retail toont incl 9%: 4,91.
        self.assertEqual(self._shipping_price(), "4.91")

    def test_shipping_full_when_toggle_off(self) -> None:
        account = self._account(pct=Decimal("10"), shipping=False)
        self.api.force_authenticate(user=account.user)
        self.assertEqual(self._shipping_price(), "5.45")  # 5,00 excl, incl 9%

    def test_guest_shipping_full(self) -> None:
        self.assertEqual(self._shipping_price(), "5.45")  # 5,00 excl, incl 9%
