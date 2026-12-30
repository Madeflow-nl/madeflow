"""Klant-zichtbaarheid: verberg-buiten-periode (lijst/detail/sitemap) + verberg-uitverkocht (lijst).

De gedeelde regel zit in ProductQuerySet.visible_for_customer (unit-getest in
products/tests/test_visibility_queryset.py); hier de consumenten: webshop-lijst,
sitemap en de crawler-productpagina.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db.models import Count, Q
from django.http import Http404, HttpRequest
from django.test import RequestFactory, TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import PriceCategory, Product, ProductCategory, ProductPrice
from shop.sitemaps import ProductSitemap
from shop.views.homepage import product_detail

DATE = date(2026, 4, 15)
WINDOW_FROM = date(2026, 4, 10)
WINDOW_UNTIL = date(2026, 4, 20)
OUTSIDE = date(2026, 4, 25)


class _ShopMixin:
    def _make_product(self, name: str, **kwargs: object) -> Product:
        product = Product.objects.create(
            name=name, tenant=self.tenant, is_active=True, **kwargs  # type: ignore[attr-defined]
        )
        ProductPrice.objects.create(
            product=product,
            category=self.retail,  # type: ignore[attr-defined]
            price=Decimal("3.50"),
            is_available=True,
        )
        return product

    def _ids(self, url: str) -> list[int]:
        resp = self.client.get(url)  # type: ignore[attr-defined]
        assert resp.status_code == 200
        return [p["id"] for p in resp.json()]


class HideOutsidePeriodListTests(_ShopMixin, TestCase):
    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.retail = PriceCategory.objects.get(slug="retail")

    def test_hidden_product_not_in_list_outside_period(self) -> None:
        product = self._make_product(
            "Stol",
            hide_outside_availability=True,
            available_from=WINDOW_FROM,
            available_until=WINDOW_UNTIL,
        )
        self.assertNotIn(product.id, self._ids(f"/api/products/?date={OUTSIDE.isoformat()}"))

    def test_hidden_product_in_list_inside_period(self) -> None:
        product = self._make_product(
            "Stol",
            hide_outside_availability=True,
            available_from=WINDOW_FROM,
            available_until=WINDOW_UNTIL,
        )
        self.assertIn(product.id, self._ids(f"/api/products/?date={DATE.isoformat()}"))

    def test_flag_off_shown_outside_period(self) -> None:
        product = self._make_product(
            "Stol",
            hide_outside_availability=False,
            available_from=WINDOW_FROM,
            available_until=WINDOW_UNTIL,
        )
        self.assertIn(product.id, self._ids(f"/api/products/?date={OUTSIDE.isoformat()}"))


class HideSoldOutListTests(_ShopMixin, TestCase):
    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.retail = PriceCategory.objects.get(slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Klant", email="k@example.com"
        )

    def _sell_out(self, product: Product) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=DATE,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("3.50"),
            total_price=Decimal("3.50"),
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("0.32"),
        )

    def test_sold_out_hidden_not_in_list_with_date(self) -> None:
        product = self._make_product("Stol", daily_capacity=1, hide_when_sold_out=True)
        self._sell_out(product)
        self.assertNotIn(product.id, self._ids(f"/api/products/?date={DATE.isoformat()}"))

    def test_sold_out_hidden_shown_without_date(self) -> None:
        """Zonder ?date kan uitverkocht niet bepaald worden -> wel tonen."""
        product = self._make_product("Stol", daily_capacity=1, hide_when_sold_out=True)
        self._sell_out(product)
        self.assertIn(product.id, self._ids("/api/products/"))

    def test_sold_out_flag_off_shown_with_badge(self) -> None:
        product = self._make_product("Stol", daily_capacity=1, hide_when_sold_out=False)
        self._sell_out(product)
        ids = self._ids(f"/api/products/?date={DATE.isoformat()}")
        self.assertIn(product.id, ids)

    def test_not_sold_out_shown(self) -> None:
        product = self._make_product("Stol", daily_capacity=5, hide_when_sold_out=True)
        self._sell_out(product)  # 1 van 5 -> niet uitverkocht
        self.assertIn(product.id, self._ids(f"/api/products/?date={DATE.isoformat()}"))


class HideOutsidePeriodSitemapTests(_ShopMixin, TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.retail = PriceCategory.objects.get(slug="retail")

    def test_hidden_product_not_in_sitemap(self) -> None:
        hidden = self._make_product(
            "Stol",
            hide_outside_availability=True,
            available_from=WINDOW_FROM,
            available_until=WINDOW_UNTIL,
        )
        normal = self._make_product("Brood")
        sitemap = ProductSitemap()
        sitemap.tenant = self.tenant
        item_ids = [p.id for p in sitemap.items()]
        self.assertNotIn(hidden.id, item_ids)
        self.assertIn(normal.id, item_ids)


class HideOutsidePeriodDetailTests(_ShopMixin, TestCase):
    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.get(pk=1)
        self.retail = PriceCategory.objects.get(slug="retail")

    def _crawler_request(self) -> HttpRequest:
        req = self.factory.get("/", HTTP_USER_AGENT="Googlebot/2.1")
        req.tenant = self.tenant  # type: ignore[attr-defined]
        return req

    def test_hidden_product_detail_404_for_crawler(self) -> None:
        """Lek-test: verborgen-buiten-periode product mag niet via directe URL lekken."""
        hidden = self._make_product(
            "Stol",
            hide_outside_availability=True,
            available_from=WINDOW_FROM,
            available_until=WINDOW_UNTIL,
        )
        with self.assertRaises(Http404):
            product_detail(self._crawler_request(), hidden.id)


class KassaOnlyChannelTests(_ShopMixin, TestCase):
    """Alleen-kassa-product (eigen vlag of via categorie) lekt niet naar klant-kanalen."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.get(pk=1)
        self.retail = PriceCategory.objects.get(slug="retail")

    def _crawler_request(self) -> HttpRequest:
        req = self.factory.get("/", HTTP_USER_AGENT="Googlebot/2.1")
        req.tenant = self.tenant  # type: ignore[attr-defined]
        return req

    def test_own_flag_hidden_from_list(self) -> None:
        hidden = self._make_product("Balie", hide_from_webshop=True)
        normal = self._make_product("Brood")
        ids = self._ids("/api/products/")
        self.assertNotIn(hidden.id, ids)
        self.assertIn(normal.id, ids)

    def test_category_flag_hidden_from_list(self) -> None:
        cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        hidden = self._make_product("Taart")
        hidden.categories.add(cat)
        self.assertNotIn(hidden.id, self._ids("/api/products/"))

    def test_kassa_only_not_in_sitemap(self) -> None:
        hidden = self._make_product("Balie", hide_from_webshop=True)
        normal = self._make_product("Brood")
        sitemap = ProductSitemap()
        sitemap.tenant = self.tenant
        item_ids = [p.id for p in sitemap.items()]
        self.assertNotIn(hidden.id, item_ids)
        self.assertIn(normal.id, item_ids)

    def test_kassa_only_detail_404_for_crawler(self) -> None:
        """Lek-test: alleen-kassa-product mag niet via directe URL lekken."""
        hidden = self._make_product("Balie", hide_from_webshop=True)
        with self.assertRaises(Http404):
            product_detail(self._crawler_request(), hidden.id)

    def test_kassa_only_category_drops_when_empty(self) -> None:
        """CategoryListView: een categorie met alleen kassa-only producten valt weg."""
        balie_cat = ProductCategory.objects.create(
            tenant=self.tenant,
            name="Balie",
            show_in_webshop=True,
            hide_products_from_webshop=True,
        )
        balie_product = self._make_product("Taart")
        balie_product.categories.add(balie_cat)
        normal_cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", show_in_webshop=True
        )
        normal_product = self._make_product("Stokbrood")
        normal_product.categories.add(normal_cat)
        slugs = [c["slug"] for c in self.client.get("/api/categories/").json()["categories"]]
        self.assertIn(normal_cat.slug, slugs)
        self.assertNotIn(balie_cat.slug, slugs)

    def test_visible_queryset_single_query(self) -> None:
        """De alleen-kassa-exclusie is een inline subquery, geen N+1 (queryset-niveau)."""
        flagged_cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        for i in range(8):
            product = self._make_product(f"P{i}")
            if i % 2:
                product.categories.add(flagged_cat)
        with self.assertNumQueries(1):
            list(
                Product.objects.for_tenant(self.tenant)
                .visible_for_customer()
                .values_list("id", flat=True)
            )

    def test_category_count_single_query(self) -> None:
        """De categorie-telling met de kassa_only-subquery is één aggregaat, geen N+1."""
        cat = ProductCategory.objects.create(tenant=self.tenant, name="Brood", show_in_webshop=True)
        for i in range(8):
            self._make_product(f"P{i}").categories.add(cat)
        kassa_only_ids = Product.objects.for_tenant(self.tenant).kassa_only().values("pk")
        visible = Q(
            products__is_active=True,
            products__prices__is_available=True,
        ) & ~Q(products__pk__in=kassa_only_ids)
        annotated = (
            ProductCategory.objects.for_tenant(self.tenant)
            .annotate(visible_count=Count("products", filter=visible, distinct=True))
            .filter(visible_count__gt=0)
        )
        with self.assertNumQueries(1):
            list(annotated)
