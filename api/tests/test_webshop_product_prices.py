"""Auto-gemergde from api/tests_webshop_prices.py (3.2.4b)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Customer
from products.models import PriceCategory, Product, ProductOption, ProductPrice, VatCategory


@override_settings(ROOT_URLCONF="shop.urls")
class WebshopProductPriceTest(TestCase):
    """Test that the webshop product list returns correct prices per PriceCategory."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        if not self.retail.is_default:
            self.retail.is_default = True
            self.retail.save(update_fields=["is_default"])
        self.wholesale = PriceCategory.objects.create(
            slug="wholesale",
            name="Wholesale",
            display_incl_vat=False,
            tenant=self.tenant,
        )
        self.product = Product.objects.create(
            name="Zuurdesembrood", sku="ZD-001", weight_grams=800, tenant=self.tenant
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("6.50")
        )
        ProductPrice.objects.create(
            product=self.product, category=self.wholesale, price=Decimal("4.80")
        )

    def test_guest_sees_retail_price(self) -> None:
        """Gast (niet ingelogd) krijgt retail prijzen."""
        response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["price"], "6.50")

    def test_guest_display_incl_vat_true(self) -> None:
        """Gast ziet display_incl_vat=true (retail default)."""
        response = self.client.get("/api/products/")
        data = response.json()
        self.assertTrue(data[0]["display_incl_vat"])

    def test_logged_in_customer_sees_own_category_price(self) -> None:
        """Ingelogde klant met wholesale category ziet wholesale prijs."""
        user = User.objects.create_user(
            username="wholesale@test.com", email="wholesale@test.com", password="testpass123"
        )
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="Wholesale Klant",
            email="wholesale@test.com",
            price_category=self.wholesale,
        )
        CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
            is_active=True,
        )
        api = APIClient()
        api.force_authenticate(user=user)
        response = api.get("/api/products/")
        data = response.json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["price"], "4.80")

    def test_logged_in_customer_display_incl_vat_false(self) -> None:
        """Ingelogde klant met wholesale category ziet display_incl_vat=false."""
        user = User.objects.create_user(
            username="ws2@test.com", email="ws2@test.com", password="testpass123"
        )
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="WS Klant 2",
            email="ws2@test.com",
            price_category=self.wholesale,
        )
        CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
            is_active=True,
        )
        api = APIClient()
        api.force_authenticate(user=user)
        response = api.get("/api/products/")
        data = response.json()
        self.assertFalse(data[0]["display_incl_vat"])

    def test_logged_in_customer_price_per_kg_uses_category(self) -> None:
        """price_per_kg berekend op basis van klantcategorie."""
        user = User.objects.create_user(
            username="ws3@test.com", email="ws3@test.com", password="testpass123"
        )
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="WS Klant 3",
            email="ws3@test.com",
            price_category=self.wholesale,
        )
        CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
            is_active=True,
        )
        api = APIClient()
        api.force_authenticate(user=user)
        response = api.get("/api/products/")
        data = response.json()
        # 4.80 / 0.8kg = 6.00
        self.assertEqual(data[0]["price_per_kg"], "6.00")

    def test_product_without_category_price_not_shown(self) -> None:
        """Product zonder prijs in klantcategorie wordt niet getoond."""
        special = PriceCategory.objects.create(
            slug="special", name="Special", display_incl_vat=False, tenant=self.tenant
        )
        user = User.objects.create_user(
            username="sp@test.com", email="sp@test.com", password="testpass123"
        )
        customer = Customer.objects.create(
            tenant=self.tenant, name="Special Klant", email="sp@test.com", price_category=special
        )
        CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
            is_active=True,
        )
        api = APIClient()
        api.force_authenticate(user=user)
        response = api.get("/api/products/")
        data = response.json()
        # Product has no price in 'special' category, so should not appear
        self.assertEqual(len(data), 0)

    def test_cross_tenant_customer_sees_retail(self) -> None:
        """Ingelogde user zonder CustomerAccount (andere tenant) ziet retail."""
        user = User.objects.create_user(
            username="other@test.com", email="other@test.com", password="testpass123"
        )
        # User has no CustomerAccount → get_customer_account returns None
        api = APIClient()
        api.force_authenticate(user=user)
        response = api.get("/api/products/")
        data = response.json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["price"], "6.50")
        self.assertTrue(data[0]["display_incl_vat"])

    def test_is_new_in_response(self) -> None:
        """is_new boolean zit in de webshop product response."""
        self.product.is_new_until = timezone.localdate() + timedelta(days=10)
        self.product.save(update_fields=["is_new_until"])
        response = self.client.get("/api/products/")
        data = response.json()
        self.assertTrue(data[0]["is_new"])

    def test_is_new_false_when_expired(self) -> None:
        """is_new=false als is_new_until verlopen is."""
        self.product.is_new_until = timezone.localdate() - timedelta(days=1)
        self.product.save(update_fields=["is_new_until"])
        response = self.client.get("/api/products/")
        data = response.json()
        self.assertFalse(data[0]["is_new"])

    def test_variant_without_own_price_inherits_parent_price(self) -> None:
        """Variant zonder eigen ProductPrice krijgt de prijs van het parent product."""
        variant = Product.objects.create(
            name="Zuurdesembrood",
            variant_name="Groot",
            sku="ZD-001-G",
            parent=self.product,
            tenant=self.tenant,
        )
        # Geen ProductPrice voor variant → moet parent prijs (6.50) teruggeven
        response = self.client.get("/api/products/")
        data = response.json()
        parent_data = next(p for p in data if p["id"] == self.product.pk)
        variant_data = next(v for v in parent_data["variants"] if v["id"] == variant.pk)
        self.assertEqual(variant_data["price"], "6.50")

    def test_variant_with_own_price_uses_own_price(self) -> None:
        """Variant met eigen ProductPrice gebruikt die i.p.v. parent prijs."""
        variant = Product.objects.create(
            name="Zuurdesembrood",
            variant_name="Klein",
            sku="ZD-001-K",
            parent=self.product,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(product=variant, category=self.retail, price=Decimal("4.50"))
        response = self.client.get("/api/products/")
        data = response.json()
        parent_data = next(p for p in data if p["id"] == self.product.pk)
        variant_data = next(v for v in parent_data["variants"] if v["id"] == variant.pk)
        self.assertEqual(variant_data["price"], "4.50")


@override_settings(ROOT_URLCONF="shop.urls")
class WebshopAccountDiscountTest(TestCase):
    """COMMIT_4: de ingelogde klant ziet zijn gekorte prijs in de catalogus.

    Retail (display_incl_vat=True, 9% BTW). Korting op excl vóór incl-conversie,
    zodat de catalogus-prijs matcht met wat COMMIT_3 als order-prijs oplevert.
    """

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.vat_low, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, name="Laag", defaults={"slug": "laag", "rate": Decimal("0.09")}
        )
        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        if not self.retail.is_default:
            self.retail.is_default = True
            self.retail.save(update_fields=["is_default"])
        self.product = Product.objects.create(
            name="Brood",
            sku="BR-1",
            is_active=True,
            weight_grams=1000,
            vat_category=self.vat_low,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("2.00")
        )
        self.option = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("1.00")
        )
        self.variant = Product.objects.create(
            name="Brood",
            variant_name="Groot",
            sku="BR-1-G",
            parent=self.product,
            vat_category=self.vat_low,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=self.variant, category=self.retail, price=Decimal("3.00")
        )

    def _api_for(self, *, pct: Decimal, options: bool = False, shipping: bool = False) -> APIClient:
        user = User.objects.create_user(
            username="disc@test.com", email="disc@test.com", password="testpass123"
        )
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="Disc Klant",
            email="disc@test.com",
            price_category=self.retail,
        )
        CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
            is_active=True,
            discount_percentage=pct,
            discount_includes_options=options,
            discount_includes_shipping=shipping,
        )
        api = APIClient()
        api.force_authenticate(user=user)
        return api

    def _product_data(self, api: APIClient) -> dict[str, Any]:
        resp = api.get("/api/products/")
        self.assertEqual(resp.status_code, 200)
        return next(p for p in resp.json() if p["id"] == self.product.pk)

    def test_catalog_price_discounted(self) -> None:
        data = self._product_data(self._api_for(pct=Decimal("10")))
        # 2.00 -10% = 1.80 excl -> incl 1.80*1.09 = 1.962 -> 1.96
        self.assertEqual(data["price"], "1.96")

    def test_guest_price_not_discounted(self) -> None:
        resp = self.client.get("/api/products/")
        data = next(p for p in resp.json() if p["id"] == self.product.pk)
        self.assertEqual(data["price"], "2.18")  # 2.00*1.09, geen korting

    def test_account_without_discount_full_price(self) -> None:
        data = self._product_data(self._api_for(pct=Decimal("0")))
        self.assertEqual(data["price"], "2.18")

    def test_price_per_kg_discounted(self) -> None:
        data = self._product_data(self._api_for(pct=Decimal("10")))
        # incl 1.962 / 1.0kg -> 1.96
        self.assertEqual(data["price_per_kg"], "1.96")

    def test_variant_price_discounted(self) -> None:
        data = self._product_data(self._api_for(pct=Decimal("10")))
        variant_data = next(v for v in data["variants"] if v["id"] == self.variant.pk)
        # 3.00 -10% = 2.70 -> incl 2.943 -> 2.94
        self.assertEqual(variant_data["price"], "2.94")

    def test_option_discounted_when_toggle_on(self) -> None:
        data = self._product_data(self._api_for(pct=Decimal("10"), options=True))
        option_data = next(o for o in data["options"] if o["id"] == self.option.pk)
        # 1.00 -10% = 0.90 -> incl 0.981 -> 0.98
        self.assertEqual(option_data["price_adjustment"], "0.98")

    def test_option_full_when_toggle_off(self) -> None:
        data = self._product_data(self._api_for(pct=Decimal("10"), options=False))
        option_data = next(o for o in data["options"] if o["id"] == self.option.pk)
        self.assertEqual(option_data["price_adjustment"], "1.09")  # 1.00*1.09, ongekort

    def test_catalog_price_matches_order_unit_price_incl(self) -> None:
        """Geen drift: catalogus-incl == per-stuk incl die de order vastlegt."""
        from datetime import date

        from orders.models import PickupLocation
        from orders.services.order_create import OrderLineInput, create_order

        api = self._api_for(pct=Decimal("10"))
        # De variant: een hoofdproduct met varianten is sinds 28 sep 2026 niet los
        # te bestellen, dus de drift-check loopt via de variantprijs.
        data = self._product_data(api)
        catalog_price = next(v for v in data["variants"] if v["id"] == self.variant.pk)["price"]

        account = CustomerAccount.objects.get(customer__email="disc@test.com")
        location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        order, _ = create_order(
            customer=account.customer,
            lines=[OrderLineInput(product_id=self.variant.pk, quantity=1)],
            fulfilment_type="pickup",
            payment_method="cod",
            price_category_slug="retail",
            pickup_date=date(2026, 2, 15),
            pickup_location=location,
            tenant=self.tenant,
            account=account,
        )
        line = order.lines.get(product=self.variant)
        self.assertEqual(str(line.unit_price_incl), catalog_price)


@override_settings(ROOT_URLCONF="shop.urls")
class WebshopPriceInclVatTest(TestCase):
    """Test that webshop prices include VAT for retail customers."""

    def setUp(self) -> None:
        from products.models import ProductOption

        self.tenant = Tenant.load()
        self.vat_low, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            name="Laag",
            defaults={"slug": "laag", "rate": Decimal("0.09")},
        )
        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        if not self.retail.is_default:
            self.retail.is_default = True
            self.retail.save(update_fields=["is_default"])
        self.wholesale = PriceCategory.objects.create(
            slug="wholesale",
            name="Wholesale",
            display_incl_vat=False,
            tenant=self.tenant,
        )
        self.product = Product.objects.create(
            name="Croissant",
            sku="CR-001",
            is_active=True,
            weight_grams=100,
            vat_category=self.vat_low,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("2.00")
        )
        ProductPrice.objects.create(
            product=self.product, category=self.wholesale, price=Decimal("1.50")
        )
        self.option = ProductOption.objects.create(
            product=self.product,
            name="Extra boter",
            price_adjustment=Decimal("0.50"),
        )

    def test_retail_guest_sees_incl_vat_price(self) -> None:
        """Retail gast ziet prijs incl BTW: 2.00 * 1.09 = 2.18."""
        response = self.client.get("/api/products/")
        data = response.json()
        product_data = next(p for p in data if p["id"] == self.product.pk)
        self.assertEqual(product_data["price"], "2.18")
        self.assertTrue(product_data["display_incl_vat"])

    def test_wholesale_customer_sees_excl_vat_price(self) -> None:
        """Wholesale klant ziet prijs excl BTW: 1.50."""
        user = User.objects.create_user(
            username="ws@test.com", email="ws@test.com", password="testpass123"
        )
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="WS Klant",
            email="ws@test.com",
            price_category=self.wholesale,
        )
        CustomerAccount.objects.create(
            user=user, customer=customer, tenant=self.tenant, is_active=True
        )
        api = APIClient()
        api.force_authenticate(user=user)
        response = api.get("/api/products/")
        data = response.json()
        product_data = next(p for p in data if p["id"] == self.product.pk)
        self.assertEqual(product_data["price"], "1.50")
        self.assertFalse(product_data["display_incl_vat"])

    def test_price_per_kg_incl_vat(self) -> None:
        """price_per_kg is incl BTW voor retail: (2.00*1.09)/0.1 = 21.80."""
        response = self.client.get("/api/products/")
        data = response.json()
        product_data = next(p for p in data if p["id"] == self.product.pk)
        self.assertEqual(product_data["price_per_kg"], "21.80")

    def test_variant_price_incl_vat(self) -> None:
        """Variant prijs is incl BTW voor retail."""
        variant = Product.objects.create(
            name="Croissant",
            variant_name="Mini",
            sku="CR-001-M",
            parent=self.product,
            vat_category=self.vat_low,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(product=variant, category=self.retail, price=Decimal("1.00"))
        response = self.client.get("/api/products/")
        data = response.json()
        parent_data = next(p for p in data if p["id"] == self.product.pk)
        variant_data = next(v for v in parent_data["variants"] if v["id"] == variant.pk)
        # 1.00 * 1.09 = 1.09
        self.assertEqual(variant_data["price"], "1.09")

    def test_variant_inherits_parent_vat_category(self) -> None:
        """Variant zonder eigen vat_category gebruikt parent vat_category."""
        variant = Product.objects.create(
            name="Croissant",
            variant_name="Groot",
            sku="CR-001-G",
            parent=self.product,
            vat_category=None,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(product=variant, category=self.retail, price=Decimal("3.00"))
        response = self.client.get("/api/products/")
        data = response.json()
        parent_data = next(p for p in data if p["id"] == self.product.pk)
        variant_data = next(v for v in parent_data["variants"] if v["id"] == variant.pk)
        # 3.00 * 1.09 = 3.27
        self.assertEqual(variant_data["price"], "3.27")

    def test_option_price_adjustment_incl_vat(self) -> None:
        """Option price_adjustment is incl BTW voor retail: 1.00 * 1.09 = 1.09."""
        self.option.price_adjustment = Decimal("1.00")
        self.option.save(update_fields=["price_adjustment"])
        response = self.client.get("/api/products/")
        data = response.json()
        product_data = next(p for p in data if p["id"] == self.product.pk)
        option_data = next(o for o in product_data["options"] if o["id"] == self.option.pk)
        self.assertEqual(option_data["price_adjustment"], "1.09")

    def test_product_without_vat_category_unchanged(self) -> None:
        """Product zonder vat_category toont excl prijs (geen conversie)."""
        product_no_vat = Product.objects.create(
            name="Zakje",
            sku="ZK-001",
            is_active=True,
            vat_category=None,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=product_no_vat, category=self.retail, price=Decimal("0.50")
        )
        response = self.client.get("/api/products/")
        data = response.json()
        product_data = next(p for p in data if p["id"] == product_no_vat.pk)
        self.assertEqual(product_data["price"], "0.50")
