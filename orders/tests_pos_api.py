"""Tests for POS API endpoints, _parse_lines, and order create integration."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff
from customers.models import Address, Customer
from orders.models import Order, PickupLocation
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductOption,
    ProductPrice,
    VatCategory,
)


class PosProductsTestBase(TestCase):
    """Shared setup for POS product API tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")

        # Price categories (may exist from seed migrations)
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail", "display_order": 0}
        )
        self.b2b, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="b2b", defaults={"name": "B2B", "display_order": 1}
        )

        # POS category
        self.cat_brood = ProductCategory.objects.create(
            tenant=self.tenant,
            name="Brood",
            slug="brood",
            is_active=True,
            show_in_pos=True,
            display_order=0,
        )

        # Active parent product
        self.croissant = Product.objects.create(
            tenant=self.tenant, name="Croissant", sku="SKU-0001"
        )
        self.croissant.categories.add(self.cat_brood)
        ProductPrice.objects.create(
            product=self.croissant, category=self.retail, price=Decimal("5.50")
        )
        ProductPrice.objects.create(
            product=self.croissant, category=self.b2b, price=Decimal("4.80")
        )

    def _url(self) -> str:
        return reverse("orders:pos_products")


class PosProductsTests(PosProductsTestBase):
    """Tests for GET pos-products endpoint."""

    def test_pos_products_returns_active_parents(self) -> None:
        """Only active parent products appear at top-level."""
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        ids = [p["id"] for p in data]
        self.assertIn(self.croissant.pk, ids)

    def test_pos_shows_hidden_outside_period_product(self) -> None:
        """Regressie: de verberg-schakelaars gelden NIET in de kassa.

        Een product dat in de webshop buiten zijn periode verborgen is, moet de
        bakker in de POS gewoon kunnen aanslaan.
        """
        from datetime import date

        hidden = Product.objects.create(
            tenant=self.tenant,
            name="Seizoensstol",
            sku="SKU-HIDE",
            hide_outside_availability=True,
            available_from=date(2026, 4, 10),
            available_until=date(2026, 4, 20),
        )
        hidden.categories.add(self.cat_brood)
        ProductPrice.objects.create(product=hidden, category=self.retail, price=Decimal("4.00"))

        resp = self.client.get(self._url())
        ids = [p["id"] for p in resp.json()]
        self.assertIn(hidden.pk, ids)

    def test_pos_products_nests_variants(self) -> None:
        """Variants are nested inside their parent product."""
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Croissant Mini",
            sku="SKU-0002",
            parent=self.croissant,
            variant_name="Mini",
        )
        ProductPrice.objects.create(product=variant, category=self.retail, price=Decimal("3.00"))

        resp = self.client.get(self._url())
        data = resp.json()
        parent = next(p for p in data if p["id"] == self.croissant.pk)
        variant_ids = [v["id"] for v in parent["variants"]]
        self.assertIn(variant.pk, variant_ids)
        # Variant should NOT appear as top-level product
        top_ids = [p["id"] for p in data]
        self.assertNotIn(variant.pk, top_ids)

    def test_pos_products_nests_options(self) -> None:
        """Active options are nested in the product."""
        opt = ProductOption.objects.create(
            product=self.croissant,
            name="Gesneden",
            price_adjustment=Decimal("0.25"),
            is_active=True,
            display_order=0,
        )
        ProductOption.objects.create(
            product=self.croissant,
            name="Inactieve optie",
            is_active=False,
            display_order=1,
        )

        resp = self.client.get(self._url())
        data = resp.json()
        parent = next(p for p in data if p["id"] == self.croissant.pk)
        option_ids = [o["id"] for o in parent["options"]]
        self.assertIn(opt.pk, option_ids)
        self.assertEqual(len(parent["options"]), 1)  # inactive excluded

    def test_pos_products_includes_all_price_categories(self) -> None:
        """Prices dict contains {slug: {excl, incl}} for all categories."""
        resp = self.client.get(self._url())
        data = resp.json()
        parent = next(p for p in data if p["id"] == self.croissant.pk)
        self.assertEqual(parent["prices"]["retail"]["excl"], "5.50")
        self.assertIn("incl", parent["prices"]["retail"])
        self.assertEqual(parent["prices"]["b2b"]["excl"], "4.80")
        self.assertIn("incl", parent["prices"]["b2b"])

    def test_pos_products_image_url_or_null(self) -> None:
        """image_url is null when no image is set."""
        resp = self.client.get(self._url())
        data = resp.json()
        parent = next(p for p in data if p["id"] == self.croissant.pk)
        self.assertIsNone(parent["image_url"])

    def test_pos_products_excludes_archived(self) -> None:
        """Archived products are excluded."""
        archived = Product.objects.create(
            tenant=self.tenant, name="Oud Brood", sku="SKU-0003", is_archived=True, is_active=False
        )
        archived.categories.add(self.cat_brood)

        resp = self.client.get(self._url())
        data = resp.json()
        ids = [p["id"] for p in data]
        self.assertNotIn(archived.pk, ids)

    def test_pos_products_requires_login(self) -> None:
        """Unauthenticated requests redirect to login."""
        self.client.logout()
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 302)


class PosProductsEdgeCaseTests(PosProductsTestBase):
    """Edge case tests for pos-products endpoint."""

    def test_pos_products_without_image(self) -> None:
        """Product without image returns image_url: null."""
        resp = self.client.get(self._url())
        data = resp.json()
        parent = next(p for p in data if p["id"] == self.croissant.pk)
        self.assertIsNone(parent["image_url"])

    def test_pos_products_without_prices(self) -> None:
        """Product without any ProductPrice record returns empty prices dict."""
        no_price = Product.objects.create(tenant=self.tenant, name="Zonder Prijs", sku="SKU-NP")
        no_price.categories.add(self.cat_brood)

        resp = self.client.get(self._url())
        data = resp.json()
        entry = next(p for p in data if p["id"] == no_price.pk)
        self.assertEqual(entry["prices"], {})

    def test_pos_products_with_inactive_options(self) -> None:
        """Only active options are included; inactive are excluded."""
        active_opt = ProductOption.objects.create(
            product=self.croissant,
            name="Gesneden",
            price_adjustment=Decimal("0.25"),
            is_active=True,
            display_order=0,
        )
        ProductOption.objects.create(
            product=self.croissant,
            name="Verwijderde Optie",
            is_active=False,
            display_order=1,
        )

        resp = self.client.get(self._url())
        data = resp.json()
        parent = next(p for p in data if p["id"] == self.croissant.pk)
        option_ids = [o["id"] for o in parent["options"]]
        self.assertEqual(option_ids, [active_opt.pk])

    def test_pos_products_variant_ordering(self) -> None:
        """Variants are returned in name order (Product default ordering)."""
        v_b = Product.objects.create(
            tenant=self.tenant,
            name="Croissant Medium",
            sku="SKU-VM",
            parent=self.croissant,
            variant_name="Medium",
        )
        ProductPrice.objects.create(product=v_b, category=self.retail, price=Decimal("4.00"))
        v_a = Product.objects.create(
            tenant=self.tenant,
            name="Croissant Klein",
            sku="SKU-VK",
            parent=self.croissant,
            variant_name="Klein",
        )
        ProductPrice.objects.create(product=v_a, category=self.retail, price=Decimal("3.00"))

        resp = self.client.get(self._url())
        data = resp.json()
        parent = next(p for p in data if p["id"] == self.croissant.pk)
        variant_names = [v["name"] for v in parent["variants"]]
        self.assertEqual(variant_names, ["Klein", "Medium"])

    def test_parse_lines_duplicate_products(self) -> None:
        """Two lines for the same product are both parsed."""
        from orders.views.order_create import _parse_lines

        lines_json = json.dumps(
            [
                {"product_id": 1, "quantity": 2},
                {"product_id": 1, "quantity": 3},
            ]
        )
        result = _parse_lines(lines_json)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].quantity, 2)
        self.assertEqual(result[1].quantity, 3)

    def test_pos_products_query_count(self) -> None:
        """Prefetch keeps query count bounded; adding products doesn't explode queries."""
        # Measure baseline with 1 product
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as baseline:
            self.client.get(self._url())
        baseline_count = len(baseline)

        # Add a second product with variant and option
        product2 = Product.objects.create(tenant=self.tenant, name="Focaccia", sku="SKU-FOC")
        product2.categories.add(self.cat_brood)
        ProductPrice.objects.create(product=product2, category=self.retail, price=Decimal("4.00"))
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Focaccia Groot",
            sku="SKU-FOCG",
            parent=product2,
            variant_name="Groot",
        )
        ProductPrice.objects.create(product=variant, category=self.retail, price=Decimal("6.00"))
        ProductOption.objects.create(
            product=product2,
            name="Olijven",
            price_adjustment=Decimal("0.50"),
            is_active=True,
            display_order=0,
        )

        with CaptureQueriesContext(connection) as with_extra:
            self.client.get(self._url())

        # Adding a product adds resolve_price queries per category + options filter.
        # Should not scale unboundedly — keep within reasonable margin.
        self.assertLessEqual(len(with_extra), baseline_count + 10)


class PosCategoriesTests(TestCase):
    """Tests for GET pos-categories endpoint."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")

    def _url(self) -> str:
        return reverse("orders:pos_categories")

    def test_pos_categories_only_show_in_pos(self) -> None:
        """Only categories with show_in_pos=True are returned."""
        pos_cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", is_active=True, show_in_pos=True
        )
        non_pos = ProductCategory.objects.create(
            tenant=self.tenant,
            name="Webshop Only",
            slug="webshop-only",
            is_active=True,
            show_in_pos=False,
        )

        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        slugs = [c["slug"] for c in data]
        self.assertIn("brood", slugs)
        self.assertNotIn("webshop-only", slugs)

    def test_pos_categories_ordered_by_display_order(self) -> None:
        """Categories are sorted by display_order, then name."""
        ProductCategory.objects.create(
            tenant=self.tenant,
            name="Gebak",
            slug="gebak",
            is_active=True,
            show_in_pos=True,
            display_order=2,
        )
        ProductCategory.objects.create(
            tenant=self.tenant,
            name="Brood",
            slug="brood",
            is_active=True,
            show_in_pos=True,
            display_order=1,
        )

        resp = self.client.get(self._url())
        data = resp.json()
        slugs = [c["slug"] for c in data]
        self.assertEqual(slugs, ["brood", "gebak"])

    def test_pos_categories_requires_login(self) -> None:
        """Unauthenticated requests redirect to login."""
        self.client.logout()
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 302)


class ParseLinesTests(TestCase):
    """Tests for _parse_lines with selected_option_ids support."""

    def test_parse_lines_with_option_ids(self) -> None:
        """selected_option_ids is correctly parsed from JSON."""
        from orders.views.order_create import _parse_lines

        lines_json = json.dumps(
            [
                {"product_id": 1, "quantity": 2, "selected_option_ids": [10, 20]},
            ]
        )
        result = _parse_lines(lines_json)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].selected_option_ids, [10, 20])

    def test_parse_lines_without_option_ids(self) -> None:
        """Backwards compatible: missing selected_option_ids defaults to empty list."""
        from orders.views.order_create import _parse_lines

        lines_json = json.dumps(
            [
                {"product_id": 1, "quantity": 2},
            ]
        )
        result = _parse_lines(lines_json)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].selected_option_ids, [])

    def test_parse_lines_invalid_json(self) -> None:
        """Invalid JSON returns empty list, no crash."""
        from orders.views.order_create import _parse_lines

        result = _parse_lines("not valid json {{{")
        self.assertEqual(result, [])


class OrderCreateIntegrationTestBase(TestCase):
    """Shared setup for order create integration tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="kassauser", password="testpass123")
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="kassauser", password="testpass123")

        # Price categories (seed data)
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail", "display_order": 0}
        )
        self.b2b, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="b2b", defaults={"name": "B2B", "display_order": 1}
        )

        # VAT category (seed data)
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)

        # POS category
        self.pos_cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood-int", is_active=True, show_in_pos=True
        )

        # Parent product with retail + b2b prices
        self.product = Product.objects.create(
            tenant=self.tenant, name="Desembrood", sku="INT-001", vat_category=self.vat_laag
        )
        self.product.categories.add(self.pos_cat)
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("5.00")
        )
        ProductPrice.objects.create(product=self.product, category=self.b2b, price=Decimal("4.00"))

        # Variant
        # Eigen hoofdproduct voor de variant: een hoofdproduct met varianten is
        # sinds 28 sep 2026 niet los te bestellen, en de andere tests bestellen
        # self.product als gewoon los product.
        variant_hoofd = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood formaten",
            sku="INT-010",
            vat_category=self.vat_laag,
        )
        self.variant = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood Groot",
            sku="INT-002",
            parent=variant_hoofd,
            variant_name="Groot",
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.variant, category=self.retail, price=Decimal("7.50")
        )
        ProductPrice.objects.create(product=self.variant, category=self.b2b, price=Decimal("6.00"))

        # Option on parent
        self.option = ProductOption.objects.create(
            product=self.product,
            name="Gesneden",
            price_adjustment=Decimal("0.25"),
            is_active=True,
            display_order=0,
        )

        # Pickup location
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )

        # Retail customer
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Retail Klant", email="retail@example.com"
        )

        # B2B customer
        self.b2b_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Bakkerij Piet",
            email="piet@bakkerij.nl",
            price_category=self.b2b,
        )

        # Shipping product (required for delivery orders)
        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP-INT",
            is_active=True,
            vat_category=self.vat_laag,
            is_shipping_fee=True,
        )
        ProductPrice.objects.create(
            product=self.shipping_product,
            category=self.retail,
            price=Decimal("6.95"),
        )

        # Customer with shipping address
        self.delivery_customer = Customer.objects.create(
            tenant=self.tenant, name="Bezorg Klant", email="bezorg@example.com"
        )
        Address.objects.create(
            customer=self.delivery_customer,
            kind="shipping",
            address_1="Keizersgracht 100",
            postcode="1015AA",
            city="Amsterdam",
            country="NL",
        )

    def _url(self) -> str:
        return reverse("orders:create")

    def _valid_post_data(self, **overrides: Any) -> dict[str, Any]:
        """Return valid POST data for a pickup order."""
        data: dict[str, Any] = {
            "customer_type": "existing",
            "existing_customer": str(self.customer.pk),
            "pickup_date": "2026-06-15",
            "fulfilment_type": "pickup",
            "pickup_location": str(self.location.pk),
            "payment_method": "cod",
            "notes": "",
            "order_lines_json": json.dumps([{"product_id": self.product.pk, "quantity": 1}]),
        }
        data.update(overrides)
        return data


class OrderCreateIntegrationTests(OrderCreateIntegrationTestBase):
    """Integration tests for end-to-end order creation via form POST."""

    def test_order_create_via_form_post_with_options(self) -> None:
        """POST with selected_option_ids stores options snapshot on OrderLine."""
        response = self.client.post(
            self._url(),
            self._valid_post_data(
                order_lines_json=json.dumps(
                    [
                        {
                            "product_id": self.product.pk,
                            "quantity": 2,
                            "selected_option_ids": [self.option.pk],
                        }
                    ]
                ),
            ),
        )

        self.assertEqual(response.status_code, 302)
        order = Order.objects.latest("id")
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 2)
        # selected_options should contain snapshot with option name
        self.assertTrue(len(line.selected_options) > 0)
        option_names = [o["name"] for o in line.selected_options]
        self.assertIn("Gesneden", option_names)

    def test_order_create_via_form_post_with_variant(self) -> None:
        """POST with variant product_id creates OrderLine pointing to variant."""
        response = self.client.post(
            self._url(),
            self._valid_post_data(
                order_lines_json=json.dumps([{"product_id": self.variant.pk, "quantity": 1}]),
            ),
        )

        self.assertEqual(response.status_code, 302)
        order = Order.objects.latest("id")
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.product, self.variant)

    def test_order_create_via_form_post_b2b_pricing(self) -> None:
        """POST with B2B customer uses B2B price category for pricing."""
        response = self.client.post(
            self._url(),
            self._valid_post_data(
                existing_customer=str(self.b2b_customer.pk),
                order_lines_json=json.dumps([{"product_id": self.product.pk, "quantity": 1}]),
            ),
        )

        self.assertEqual(response.status_code, 302)
        order = Order.objects.latest("id")
        line = order.lines.first()
        assert line is not None
        # B2B price is 4.00 (excl VAT base), retail is 5.00
        # unit_price should reflect B2B pricing, not retail
        retail_line_price = Decimal("5.00")
        self.assertNotEqual(line.unit_price, retail_line_price)

    def test_order_create_via_form_post_empty_lines(self) -> None:
        """POST with empty order_lines_json returns error, no order created."""
        initial_count = Order.objects.count()

        response = self.client.post(
            self._url(),
            self._valid_post_data(order_lines_json=""),
        )

        self.assertEqual(response.status_code, 200)  # re-renders form
        self.assertEqual(Order.objects.count(), initial_count)
        messages_list = list(response.context["messages"])
        self.assertTrue(any("product" in str(m).lower() for m in messages_list))

    def test_order_create_via_form_post_new_customer(self) -> None:
        """POST with customer_type=new creates customer and order."""
        initial_customer_count = Customer.objects.count()

        response = self.client.post(
            self._url(),
            self._valid_post_data(
                customer_type="new",
                existing_customer="",
                new_customer_name="Jan de Bakker",
                new_customer_email="jan@bakker.nl",
                new_customer_phone="0612345678",
            ),
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(Customer.objects.count(), initial_customer_count + 1)

        new_customer = Customer.objects.get(email="jan@bakker.nl")
        self.assertEqual(new_customer.name, "Jan de Bakker")
        self.assertEqual(new_customer.phone, "0612345678")

        order = Order.objects.latest("id")
        self.assertEqual(order.customer, new_customer)

    def test_order_create_via_form_post_delivery(self) -> None:
        """POST with fulfilment_type=delivery uses customer shipping address."""
        response = self.client.post(
            self._url(),
            self._valid_post_data(
                existing_customer=str(self.delivery_customer.pk),
                fulfilment_type="delivery",
                delivery_date="2026-02-20",
                pickup_location="",
            ),
        )

        self.assertEqual(response.status_code, 302)
        order = Order.objects.latest("id")
        self.assertEqual(order.fulfilment_type, "delivery")
        self.assertEqual(order.shipping_address_1, "Keizersgracht 100")
        self.assertEqual(order.shipping_city, "Amsterdam")


class PosProductsPricingStructureTests(PosProductsTestBase):
    """Tests for the {slug: {excl, incl}} pricing structure."""

    def setUp(self) -> None:
        super().setUp()
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.croissant.vat_category = self.vat_laag
        self.croissant.save(update_fields=["vat_category"])

    def test_prices_have_excl_incl(self) -> None:
        """Each price entry has both excl and incl keys."""
        resp = self.client.get(self._url())
        data = resp.json()
        parent = next(p for p in data if p["id"] == self.croissant.pk)
        retail_price = parent["prices"]["retail"]
        self.assertIn("excl", retail_price)
        self.assertIn("incl", retail_price)
        self.assertEqual(retail_price["excl"], "5.50")
        # 5.50 * 1.09 = 6.00 (rounded)
        self.assertEqual(retail_price["incl"], "6.00")

    def test_derived_category_price(self) -> None:
        """Derived category with 15% discount shows correct price."""
        horeca = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            source_category=self.retail,
            discount_percentage=Decimal("15.00"),
        )
        resp = self.client.get(self._url())
        data = resp.json()
        parent = next(p for p in data if p["id"] == self.croissant.pk)
        # 5.50 * (1 - 0.15) = 4.68 excl
        self.assertEqual(parent["prices"]["horeca"]["excl"], "4.68")

    def test_option_has_category_adjustment_matrix(self) -> None:
        """Options expose a per-categorie meerprijs-matrix ({slug: {excl, incl}}).

        COMMIT_7: opties zijn nu categorie-bewust net als de prijzen. Zonder eigen
        per-categorie rij valt elke categorie terug op het flat-bedrag (B1).
        """
        opt = ProductOption.objects.create(
            product=self.croissant,
            name="Gesneden",
            price_adjustment=Decimal("0.50"),
            is_active=True,
        )
        resp = self.client.get(self._url())
        data = resp.json()
        parent = next(p for p in data if p["id"] == self.croissant.pk)
        option = next(o for o in parent["options"] if o["id"] == opt.pk)
        self.assertEqual(option["price_adjustments"]["retail"]["excl"], "0.50")
        self.assertIn("incl", option["price_adjustments"]["retail"])
        self.assertEqual(option["price_adjustments"]["b2b"]["excl"], "0.50")

    def test_variant_prices_excl_incl(self) -> None:
        """Variant prices also have {excl, incl} structure."""
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Croissant Mini",
            sku="SKU-MINI",
            parent=self.croissant,
            variant_name="Mini",
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(product=variant, category=self.retail, price=Decimal("3.00"))
        resp = self.client.get(self._url())
        data = resp.json()
        parent = next(p for p in data if p["id"] == self.croissant.pk)
        v = next(v for v in parent["variants"] if v["id"] == variant.pk)
        self.assertEqual(v["prices"]["retail"]["excl"], "3.00")
        self.assertEqual(v["prices"]["retail"]["incl"], "3.27")  # 3.00 * 1.09


class PosProductsAvailabilityTests(PosProductsTestBase):
    """Tests for availability fields in POS products API."""

    def test_pos_products_includes_availability_fields(self) -> None:
        """POS products response includes available_from, available_until, available_days."""
        self.croissant.available_days = [3, 6]
        self.croissant.save(update_fields=["available_days"])

        resp = self.client.get(self._url())
        data = resp.json()
        product = next(p for p in data if p["id"] == self.croissant.pk)
        self.assertEqual(product["available_days"], [3, 6])
        self.assertIsNone(product["available_from"])
        self.assertIsNone(product["available_until"])
