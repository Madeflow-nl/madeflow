"""COMMIT_7: POS/picker optiebedrag prijscategorie-bewust.

`picker_query` resolved het optiebedrag voor de klant-prijscategorie en verbergt
onbeschikbare opties (consistent met order_create + webshop). `pos_products`
geeft een per-categorie meerprijs-matrix (`{slug: {excl, incl}}`), net als de
gewone prijzen. Beide via `resolve_option_adjustment`, geen platte read meer.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Tenant, TenantStaff
from orders.services.picker_query import get_picker_products_page
from products.models import (
    PriceCategory,
    Product,
    ProductOption,
    ProductOptionPrice,
    ProductPrice,
    VatCategory,
)


class _PosOptionBase(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="baker", password="pw")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="baker", password="pw")
        self.vat, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.09")}
        )
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "is_default": True, "display_order": 0},
        )
        self.zakelijk = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="zakelijk",
            name="Zakelijk",
            display_incl_vat=False,
            is_active=True,
            display_order=1,
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Desembrood", sku="DB-1", vat_category=self.vat
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("2.00")
        )
        ProductPrice.objects.create(
            product=self.product, category=self.zakelijk, price=Decimal("2.00")
        )
        # Flat B1 bewust hoog; eigen rij voor zakelijk = 0.40 (bewijst dat de rij wint).
        self.option = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("9.99")
        )
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.zakelijk,
            price_adjustment=Decimal("0.40"),
            is_available=True,
        )


class PickerOptionCategoryTests(_PosOptionBase):
    """picker_query: optiebedrag volgt de geresolvede klant-categorie."""

    def _options(self, slug: str) -> list[dict[str, Any]]:
        page = get_picker_products_page(self.tenant, "", 1, 50, None, slug)
        prod = next(p for p in page["products"] if p["id"] == self.product.id)
        options: list[dict[str, Any]] = prod["options"]
        return options

    def test_zakelijk_uses_category_price(self) -> None:
        opts = self._options("zakelijk")
        self.assertEqual(opts[0]["price_adjustment"], "0.40")  # niet de flat 9.99
        self.assertEqual(opts[0]["price_adjustment_incl"], "0.44")  # 0.40 * 1.09

    def test_retail_falls_back_to_flat(self) -> None:
        opts = self._options("retail")  # geen retail-rij -> B1-terugval
        self.assertEqual(opts[0]["price_adjustment"], "9.99")

    def test_unavailable_option_hidden(self) -> None:
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.retail,
            price_adjustment=Decimal("0.40"),
            is_available=False,
        )
        self.assertEqual(self._options("retail"), [])  # verborgen, net als webshop

    def test_no_n_plus_one_over_options(self) -> None:
        for i in range(3):
            opt = ProductOption.objects.create(
                product=self.product, name=f"Optie {i}", price_adjustment=Decimal("0.10")
            )
            ProductOptionPrice.objects.create(
                option=opt, category=self.zakelijk, price_adjustment=Decimal("0.20")
            )
        with CaptureQueriesContext(connection) as ctx:
            get_picker_products_page(self.tenant, "", 1, 50, None, "zakelijk")
        # 4 opties x 2 categorieen mag geen query-explosie geven (prefetch).
        self.assertLess(len(ctx), 25)


class PosProductsOptionMatrixTests(_PosOptionBase):
    """pos_products: opties als per-categorie meerprijs-matrix."""

    def test_options_matrix_per_category(self) -> None:
        resp = self.client.get(reverse("orders:pos_products"))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        prod = next(p for p in data if p["id"] == self.product.id)
        opt = next(o for o in prod["options"] if o["id"] == self.option.id)
        # zakelijk eigen rij 0.40; retail B1-terugval op de flat 9.99.
        self.assertEqual(opt["price_adjustments"]["zakelijk"]["excl"], "0.40")
        self.assertEqual(opt["price_adjustments"]["retail"]["excl"], "9.99")
        self.assertIn("incl", opt["price_adjustments"]["zakelijk"])

    def test_unavailable_category_omitted(self) -> None:
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.retail,
            price_adjustment=Decimal("0.40"),
            is_available=False,
        )
        resp = self.client.get(reverse("orders:pos_products"))
        data = resp.json()
        prod = next(p for p in data if p["id"] == self.product.id)
        opt = next(o for o in prod["options"] if o["id"] == self.option.id)
        self.assertNotIn("retail", opt["price_adjustments"])  # onbeschikbaar -> weg
        self.assertIn("zakelijk", opt["price_adjustments"])
