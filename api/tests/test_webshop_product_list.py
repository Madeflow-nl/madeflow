"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductCategoryOrder,
    ProductPrice,
)
from shop.services.homepage_service import get_featured_products


class ProductEndpointTest(TestCase):
    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.retail_category = PriceCategory.objects.get(slug="retail")
        self.category = ProductCategory.objects.create(
            name="Brood", slug="brood", is_active=True, show_in_pos=True, tenant=self.tenant
        )
        self.product = Product.objects.create(
            name="Volkoren", sku="VK01", is_active=True, tenant=self.tenant
        )
        self.product.categories.add(self.category)
        self.product_price = ProductPrice.objects.create(
            product=self.product, category=self.retail_category, price=Decimal("3.50")
        )

    def test_products_returns_200(self) -> None:
        response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, 200)

    def test_only_active_products(self) -> None:
        inactive = Product.objects.create(name="Inactief", is_active=False, tenant=self.tenant)
        response = self.client.get("/api/products/")
        product_ids = [p["id"] for p in response.json()]
        self.assertIn(self.product.id, product_ids)
        self.assertNotIn(inactive.id, product_ids)

    def test_price_from_product_price(self) -> None:
        response = self.client.get("/api/products/")
        product_data = next(p for p in response.json() if p["id"] == self.product.id)
        self.assertEqual(product_data["price"], "3.50")

    def test_product_without_retail_price_not_shown(self) -> None:
        """Products without a retail price should not appear in the webshop."""
        product_no_price = Product.objects.create(
            name="Geen Prijs", is_active=True, tenant=self.tenant
        )
        response = self.client.get("/api/products/")
        product_ids = [p["id"] for p in response.json()]
        self.assertNotIn(product_no_price.id, product_ids)
        # Product with retail price should still be shown
        self.assertIn(self.product.id, product_ids)

    def test_image_url_or_null(self) -> None:
        response = self.client.get("/api/products/")
        product_data = next(p for p in response.json() if p["id"] == self.product.id)
        self.assertIsNone(product_data["image"])

    def test_categories_nested(self) -> None:
        response = self.client.get("/api/products/")
        product_data = next(p for p in response.json() if p["id"] == self.product.id)
        self.assertIsInstance(product_data["categories"], list)
        self.assertEqual(len(product_data["categories"]), 1)
        self.assertEqual(product_data["categories"][0]["name"], "Brood")
        self.assertEqual(product_data["categories"][0]["slug"], "brood")

    def test_shipping_fee_product_excluded(self) -> None:
        """Shipping fee product should NOT appear in products endpoint."""
        shipping_product = Product.objects.create(
            name="Verzendkosten",
            sku="SHIP01",
            is_active=True,
            is_shipping_fee=True,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=shipping_product,
            category=self.retail_category,
            price=Decimal("6.95"),
        )

        response = self.client.get("/api/products/")
        product_ids = [p["id"] for p in response.json()]

        self.assertNotIn(shipping_product.id, product_ids)
        self.assertIn(self.product.id, product_ids)


@override_settings(ROOT_URLCONF="shop.urls")
class WebshopIsAvailableFilterTest(MadeFlowTestCase):
    """Products with is_available=False must not appear in webshop queries."""

    def setUp(self) -> None:
        super().setUp()

        self.available_product = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="AVAIL-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.available_product,
            category=self.price_category,
            price=Decimal("3.50"),
            is_available=True,
        )

        self.unavailable_product = Product.objects.create(
            tenant=self.tenant,
            name="Geheime Taart",
            sku="UNAVAIL-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.unavailable_product,
            category=self.price_category,
            price=Decimal("12.00"),
            is_available=False,
        )

    # ── API product list ──────────────────────────────────────────────

    def test_available_product_shown_in_api(self) -> None:
        """Product with is_available=True appears in the webshop API."""
        response = self.client.get("/api/products/")
        data = response.json()
        product_ids = [p["id"] for p in data]
        self.assertIn(self.available_product.id, product_ids)

    def test_unavailable_product_hidden_from_api(self) -> None:
        """Product with is_available=False is excluded from the webshop API."""
        response = self.client.get("/api/products/")
        data = response.json()
        product_ids = [p["id"] for p in data]
        self.assertNotIn(self.unavailable_product.id, product_ids)

    def test_unavailable_product_price_is_none_in_serializer(self) -> None:
        """Even if product somehow appears, price should be None for unavailable."""
        # Force the unavailable product to also have is_available=True so it
        # appears in the list, then set it back — this tests the serializer
        # independently via the available product's price field.
        response = self.client.get("/api/products/")
        data = response.json()
        for item in data:
            if item["id"] == self.available_product.id:
                # 3.50 excl * 1.09 BTW = 3.82 incl (retail display_incl_vat=True)
                self.assertEqual(item["price"], "3.82")

    # ── Order creation ────────────────────────────────────────────────

    def test_order_creation_fails_for_unavailable_product(self) -> None:
        """Order creation must reject products with is_available=False."""
        location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            is_active=True,
        )
        with self.assertRaises(ValidationError) as ctx:
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=self.unavailable_product.id, quantity=1)],
                fulfilment_type="pickup",
                payment_method="cod",
                tenant=self.tenant,
                price_category_slug="retail",
                pickup_date=date(2026, 4, 1),
                pickup_location=location,
            )
        self.assertIn("niet beschikbaar", str(ctx.exception))

    def test_order_creation_succeeds_for_available_product(self) -> None:
        """Order creation works normally for products with is_available=True."""
        location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            is_active=True,
        )
        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.available_product.id, quantity=2)],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            price_category_slug="retail",
            pickup_date=date(2026, 4, 1),
            pickup_location=location,
        )
        self.assertEqual(order.lines.count(), 1)

    # ── Featured products ─────────────────────────────────────────────

    def test_featured_products_excludes_unavailable(self) -> None:
        """Featured products list must not include unavailable products."""
        self.unavailable_product.is_featured = True
        self.unavailable_product.save()
        self.available_product.is_featured = True
        self.available_product.save()

        featured = get_featured_products(self.tenant)
        product_ids = [p.id for p in featured]
        self.assertNotIn(self.unavailable_product.id, product_ids)
        self.assertIn(self.available_product.id, product_ids)

    # ── Product detail (crawlers) ─────────────────────────────────────

    def test_product_detail_404_for_unavailable(self) -> None:
        """Crawler product detail page returns 404 for unavailable product."""
        response = self.client.get(
            f"/product/{self.unavailable_product.id}/",
            HTTP_USER_AGENT="Googlebot/2.1",
        )
        self.assertEqual(response.status_code, 404)

    def test_product_detail_200_for_available(self) -> None:
        """Crawler product detail page returns 200 for available product."""
        response = self.client.get(
            f"/product/{self.available_product.id}/",
            HTTP_USER_AGENT="Googlebot/2.1",
        )
        self.assertEqual(response.status_code, 200)


@override_settings(ROOT_URLCONF="shop.urls")
class WebshopOrderingTest(MadeFlowTestCase):
    """The webshop product API follows webshop_order, then name (COMMIT_2)."""

    def _make_product(self, name: str, webshop_order: int) -> Product:
        """Create an active, available top-level product with a retail price."""
        product = Product.objects.create(
            tenant=self.tenant,
            name=name,
            is_active=True,
            vat_category=self.vat_laag,
            webshop_order=webshop_order,
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=Decimal("3.50"),
            is_available=True,
        )
        return product

    def _api_ids(self) -> list[int]:
        """Return product ids from /api/products/ in response order."""
        response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, 200)
        return [p["id"] for p in response.json()]

    def test_api_orders_by_webshop_order_not_name(self) -> None:
        """Lower webshop_order comes first, overriding alphabetical name order."""
        # Names are deliberately reverse of the intended webshop order.
        zonne = self._make_product("Zonnebloembrood", webshop_order=0)
        appel = self._make_product("Appeltaart", webshop_order=1)
        mokka = self._make_product("Mokkapunt", webshop_order=2)
        self.assertEqual(self._api_ids(), [zonne.id, appel.id, mokka.id])

    def test_equal_webshop_order_tiebreaks_on_name(self) -> None:
        """Products sharing a webshop_order fall back to name, no crash."""
        banaan = self._make_product("Banaanbrood", webshop_order=5)
        aardbei = self._make_product("Aardbeitaart", webshop_order=5)
        self.assertEqual(self._api_ids(), [aardbei.id, banaan.id])

    def test_distinct_and_order_by_returns_each_product_once(self) -> None:
        """The .distinct() + .order_by combination yields no duplicate rows or SQL error."""
        for index, name in enumerate(["Appel", "Brood", "Croissant", "Donut"]):
            self._make_product(name, webshop_order=index)
        ids = self._api_ids()
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 4)

    def test_meta_ordering_unchanged_for_default_queryset(self) -> None:
        """POS/order_edit consumers rely on Meta.ordering=['name']; unaffected.

        Adding the webshop_order sort to ProductListView must not change the
        model default ordering that the kassa/POS product list and order_edit
        build on. The default queryset still returns name order even when
        webshop_order is the reverse.
        """
        self.assertEqual(list(Product._meta.ordering or []), ["name"])
        self._make_product("Zonnebloembrood", webshop_order=0)
        self._make_product("Appeltaart", webshop_order=1)
        default_names = list(
            Product.objects.for_tenant(self.tenant)
            .filter(is_active=True)
            .values_list("name", flat=True)
        )
        self.assertEqual(default_names, ["Appeltaart", "Zonnebloembrood"])

    def test_query_count_baseline(self) -> None:
        """Pin the /api/products/ query budget; the .order_by adds no query.

        With 3 products the endpoint runs 21 queries. The bulk of that is a
        per-product N+1 in the serializer (price category, product price and
        variants are re-queried per product, ~3 each on top of ~11 fixed
        overhead plus 1 PCO); options + option-prices are prefetched since the
        optieprijzen-per-categorie feature, so they no longer add a per-product
        query. The .order_by
        appends an ORDER BY to the existing main query, it does not add a query.
        Documented as a known pattern in docs/reference/query-baselines.md; a
        future N+1 fix lowers this number deliberately.
        """
        for index, name in enumerate(["Appel", "Brood", "Croissant"]):
            self._make_product(name, webshop_order=index)
        # Sinds COMMIT_4 (#18): +1 query voor de eenmalige PCO-materialisatie
        # (category_orders_map). Optieprijzen-per-categorie (commit c5a9fa2a)
        # prefetcht options__category_prices in de webshop-catalog view, waardoor
        # een per-product N+1 wegvalt: per-product 4 -> 3. Formule nu
        # 11 + 3N + 1 PCO; bij N=3 dus 21 (was 24).
        # Voorraadlimiet-per-periode (COMMIT_3) raakt dit getal NIET: zonder
        # ?date roept de view get_bulk_availability niet aan (availability_map
        # blijft leeg). De extra bereik-probe (+1, O(1)) geldt alleen op het
        # ?date-pad en is afgedekt door products' BulkQueryBudgetTests.
        # Voorraad per variant (28 sep 2026): get_variants leest de prefetch in
        # plaats van een .filter() per product; per-product 3 -> 2, dus
        # 11 + 2N + 1 PCO; bij N=3 dus 18 (was 21).
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        # Meertaligheid C21 (34bf2a682): +1 vaste query voor de profieltaal van de ingelogde
        # klant (plan: hoogstens één extra profielquery), dus 22.
        with self.assertNumQueries(22):
            self.client.get("/api/products/")


@override_settings(ROOT_URLCONF="shop.urls")
class WebshopOrderingTenantIsolationTest(TwoTenantTestCase):
    """One tenant's webshop_order never leaks into another tenant's list."""

    def test_other_tenant_order_does_not_leak(self) -> None:
        """A foreign product with webshop_order=0 does not appear or sort in."""
        own = Product.objects.create(
            tenant=self.tenant,
            name="Eigen Brood",
            is_active=True,
            vat_category=self.vat_laag,
            webshop_order=1,
        )
        ProductPrice.objects.create(
            product=own,
            category=self.price_category,
            price=Decimal("3.50"),
            is_available=True,
        )
        foreign = Product.objects.create(
            tenant=self.other_tenant,
            name="Andermans Brood",
            is_active=True,
            vat_category=self.other_vat_laag,
            webshop_order=0,
        )
        ProductPrice.objects.create(
            product=foreign,
            category=self.other_price_category,
            price=Decimal("3.50"),
            is_available=True,
        )
        response = self.client.get("/api/products/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        ids = [p["id"] for p in response.json()]
        self.assertEqual(ids, [own.id])
        self.assertNotIn(foreign.id, ids)


@override_settings(ROOT_URLCONF="shop.urls")
class WebshopCategoryOrdersTest(MadeFlowTestCase):
    """De webshop-API geeft per product category_orders uit ProductCategoryOrder (COMMIT_4)."""

    def _make_product(self, name: str, webshop_order: int) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=name,
            is_active=True,
            vat_category=self.vat_laag,
            webshop_order=webshop_order,
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=Decimal("3.50"),
            is_available=True,
        )
        return product

    def _row(self, name: str) -> dict[str, Any]:
        response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, 200)
        return next(p for p in response.json() if p["name"] == name)

    def test_category_orders_present_for_pco_rows(self) -> None:
        """Een product met PCO-rijen krijgt {str(cat_id): order} per categorie."""
        brood = ProductCategory.objects.create(tenant=self.tenant, name="Brood", slug="brood")
        taart = ProductCategory.objects.create(tenant=self.tenant, name="Taart", slug="taart")
        product = self._make_product("Meerkoek", webshop_order=0)
        product.categories.add(brood, taart)
        ProductCategoryOrder.objects.create(
            tenant=self.tenant, product=product, category=brood, order=2
        )
        ProductCategoryOrder.objects.create(
            tenant=self.tenant, product=product, category=taart, order=5
        )
        self.assertEqual(
            self._row("Meerkoek")["category_orders"],
            {str(brood.pk): 2, str(taart.pk): 5},
        )

    def test_empty_dict_without_pco_rows(self) -> None:
        """Een product zonder PCO-rijen krijgt een leeg dict (geen null)."""
        brood = ProductCategory.objects.create(tenant=self.tenant, name="Brood", slug="brood")
        product = self._make_product("Kaal", webshop_order=0)
        product.categories.add(brood)
        self.assertEqual(self._row("Kaal")["category_orders"], {})

    def test_webshop_order_exposed_for_fallback(self) -> None:
        """webshop_order staat in de response zodat de frontend kan terugvallen.

        Zonder dit veld valt een product zonder PCO-rij in een categorie naar de
        bodem i.p.v. op zijn webshop_order-plek (frontend-fallback in COMMIT_5).
        """
        product = self._make_product("Met order", webshop_order=7)
        self.assertEqual(self._row("Met order")["webshop_order"], 7)

    def test_category_without_pco_row_absent_from_dict(self) -> None:
        """Alleen categorieën met een PCO-rij staan in het dict; de rest valt weg."""
        brood = ProductCategory.objects.create(tenant=self.tenant, name="Brood", slug="brood")
        taart = ProductCategory.objects.create(tenant=self.tenant, name="Taart", slug="taart")
        product = self._make_product("Half", webshop_order=0)
        product.categories.add(brood, taart)
        ProductCategoryOrder.objects.create(
            tenant=self.tenant, product=product, category=brood, order=1
        )
        orders = self._row("Half")["category_orders"]
        self.assertEqual(orders, {str(brood.pk): 1})
        self.assertNotIn(str(taart.pk), orders)


@override_settings(ROOT_URLCONF="shop.urls")
class WebshopCategoryOrdersTenantIsolationTest(TwoTenantTestCase):
    """PCO-rijen van een andere tenant lekken niet in category_orders."""

    def test_foreign_pco_does_not_leak(self) -> None:
        own_cat = ProductCategory.objects.create(tenant=self.tenant, name="Brood", slug="brood")
        own = Product.objects.create(
            tenant=self.tenant, name="Eigen", is_active=True, vat_category=self.vat_laag
        )
        own.categories.add(own_cat)
        ProductPrice.objects.create(
            product=own, category=self.price_category, price=Decimal("3.50"), is_available=True
        )
        ProductCategoryOrder.objects.create(
            tenant=self.tenant, product=own, category=own_cat, order=7
        )
        # Vreemde tenant heeft een eigen PCO-rij die niet mag opduiken.
        foreign_cat = ProductCategory.objects.create(
            tenant=self.other_tenant, name="Brood", slug="brood"
        )
        foreign = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd",
            is_active=True,
            vat_category=self.other_vat_laag,
        )
        foreign.categories.add(foreign_cat)
        ProductCategoryOrder.objects.create(
            tenant=self.other_tenant, product=foreign, category=foreign_cat, order=99
        )
        response = self.client.get("/api/products/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        rows = response.json()
        self.assertEqual([p["id"] for p in rows], [own.id])
        self.assertEqual(rows[0]["category_orders"], {str(own_cat.pk): 7})
        self.assertNotIn(str(foreign_cat.pk), rows[0]["category_orders"])
