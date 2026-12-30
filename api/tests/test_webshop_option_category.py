"""Webshop-catalog: optieprijs per prijscategorie + onbeschikbare opties filteren.

COMMIT_4 (optieprijzen-per-categorie). De webshop toont per optie het bedrag dat
voor de klant-prijscategorie geldt, verbergt opties die voor die categorie uit
staan, en de checkout-buitendeur weigert een onbeschikbare optie (400).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APIRequestFactory

from accounts.models import CustomerAccount
from api.serializers.webshop_catalog import ProductSerializer
from api.serializers.webshop_order import OrderCreateSerializer
from core.models import Tenant
from customers.models import Customer
from orders.models import PickupLocation
from products.models import (
    PriceCategory,
    Product,
    ProductOption,
    ProductOptionPrice,
    ProductPrice,
    VatCategory,
)
from products.services.keuzes import keuzes_voor


@override_settings(ROOT_URLCONF="shop.urls")
class WebshopOptionCategoryDisplayTests(TestCase):
    """get_options/get_price_adjustment per prijscategorie."""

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
        self.wholesale = PriceCategory.objects.create(
            slug="wholesale", name="Wholesale", display_incl_vat=False, tenant=self.tenant
        )
        self.product = Product.objects.create(
            name="Desembrood",
            sku="DB-1",
            is_active=True,
            weight_grams=800,
            vat_category=self.vat_low,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("2.00")
        )
        ProductPrice.objects.create(
            product=self.product, category=self.wholesale, price=Decimal("2.00")
        )
        # Flat B1 bewust hoog: bewijst dat de per-categorie rij wint.
        self.option = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("9.99")
        )

    def _wholesale_api(self) -> APIClient:
        user = User.objects.create_user(
            username="ws@test.com", email="ws@test.com", password="testpass123"
        )
        customer = Customer.objects.create(
            tenant=self.tenant, name="WS", email="ws@test.com", price_category=self.wholesale
        )
        CustomerAccount.objects.create(
            user=user, customer=customer, tenant=self.tenant, is_active=True
        )
        api = APIClient()
        api.force_authenticate(user=user)
        return api

    def _option_data(self, payload: list[dict[str, Any]]) -> dict[str, Any]:
        product_data = next(p for p in payload if p["id"] == self.product.pk)
        return next(o for o in product_data["options"] if o["id"] == self.option.pk)

    def test_retail_and_wholesale_see_different_amount(self) -> None:
        """Zelfde optie: retail-gast ziet 0.00, zakelijke klant ziet 0.40."""
        ProductOptionPrice.objects.create(
            option=self.option, category=self.retail, price_adjustment=Decimal("0.00")
        )
        ProductOptionPrice.objects.create(
            option=self.option, category=self.wholesale, price_adjustment=Decimal("0.40")
        )
        # Retail-gast (display incl): 0.00 -> incl 0.00.
        retail_resp = self.client.get("/api/products/")
        self.assertEqual(self._option_data(retail_resp.json())["price_adjustment"], "0.00")
        # Wholesale (display excl): 0.40.
        ws_resp = self._wholesale_api().get("/api/products/")
        self.assertEqual(self._option_data(ws_resp.json())["price_adjustment"], "0.40")

    def test_incl_derivation_matches_helper(self) -> None:
        """Getoond incl-bedrag = price_excl_to_incl(resolved_excl, vat_rate)."""
        from pricing.utils import price_excl_to_incl

        ProductOptionPrice.objects.create(
            option=self.option, category=self.retail, price_adjustment=Decimal("0.40")
        )
        resp = self.client.get("/api/products/")
        expected = str(price_excl_to_incl(Decimal("0.40"), self.vat_low.rate))
        self.assertEqual(self._option_data(resp.json())["price_adjustment"], expected)
        self.assertEqual(expected, "0.44")  # 0.40 * 1.09 = 0.436 -> 0.44

    def test_unavailable_option_hidden(self) -> None:
        """Optie met is_available=False voor de categorie staat niet in de output."""
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.retail,
            price_adjustment=Decimal("0.40"),
            is_available=False,
        )
        resp = self.client.get("/api/products/")
        product_data = next(p for p in resp.json() if p["id"] == self.product.pk)
        self.assertEqual(product_data["options"], [])

    def test_b1_fallback_when_no_row(self) -> None:
        """Geen per-categorie rij -> flat price_adjustment (B1), incl-conversie."""
        resp = self.client.get("/api/products/")
        # 9.99 * 1.09 = 10.8891 -> 10.89
        self.assertEqual(self._option_data(resp.json())["price_adjustment"], "10.89")

    def test_no_n_plus_one_over_options(self) -> None:
        """Query-vangnet: met de keuzes vooraf uit de centrale bron geen N+1 over opties."""
        # Extra opties + categorie-rijen, zodat N>1 een N+1 zou blootleggen.
        for i in range(3):
            opt = ProductOption.objects.create(
                product=self.product, name=f"Optie {i}", price_adjustment=Decimal("0.10")
            )
            ProductOptionPrice.objects.create(
                option=opt, category=self.retail, price_adjustment=Decimal("0.20")
            )
        ProductOptionPrice.objects.create(
            option=self.option, category=self.retail, price_adjustment=Decimal("0.40")
        )
        product = Product.objects.filter(pk=self.product.pk).select_related("vat_category").first()
        assert product is not None
        ctx = {
            "price_category": self.retail,
            "display_incl_vat": True,
            "account": None,
            "keuzes": keuzes_voor([product], self.retail),
        }
        serializer = ProductSerializer(context=ctx)
        # Prefetch is al uitgevoerd; serialiseren mag geen extra query doen.
        with self.assertNumQueries(0):
            options_data = serializer.get_options(product)
        self.assertEqual(len(options_data), 4)


@override_settings(ROOT_URLCONF="shop.urls")
class WebshopOptionCheckoutGateTests(TestCase):
    """Checkout-buitendeur weigert een optie die voor de klant-categorie uit staat."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        if not self.retail.is_default:
            self.retail.is_default = True
            self.retail.save(update_fields=["is_default"])
        self.product = Product.objects.create(
            name="Desembrood", sku="DB-2", is_active=True, tenant=self.tenant
        )
        self.option = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.40")
        )
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        # Optie uitgezet voor retail.
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.retail,
            price_adjustment=Decimal("0.40"),
            is_available=False,
        )

    def _request(self) -> object:
        from django.contrib.auth.models import AnonymousUser

        request = APIRequestFactory().post("/api/checkout/")
        request.user = AnonymousUser()  # gast -> retail-default categorie
        request.tenant = self.tenant
        return request

    def test_checkout_rejects_unavailable_option(self) -> None:
        """POST met onbeschikbare optie -> is_valid False, veldnaam selected_option_ids."""
        data = {
            "customer_name": "Jan",
            "customer_email": "jan@example.com",
            "customer_phone": "0612345678",
            "fulfilment_type": "pickup",
            "pickup_date": (timezone.localdate() + timedelta(days=7)).isoformat(),
            "pickup_location_id": self.location.pk,
            "payment_method": "cod",
            "lines": [
                {
                    "product_id": self.product.pk,
                    "quantity": 1,
                    "selected_option_ids": [self.option.pk],
                }
            ],
        }
        serializer = OrderCreateSerializer(data=data, context={"request": self._request()})
        self.assertFalse(serializer.is_valid())
        self.assertIn("selected_option_ids", serializer.errors)

    def test_checkout_allows_available_option(self) -> None:
        """Dezelfde optie beschikbaar (is_available=True) -> geen optie-fout."""
        ProductOptionPrice.objects.filter(option=self.option, category=self.retail).update(
            is_available=True
        )
        data = {
            "customer_name": "Jan",
            "customer_email": "jan@example.com",
            "customer_phone": "0612345678",
            "fulfilment_type": "pickup",
            "pickup_date": (timezone.localdate() + timedelta(days=7)).isoformat(),
            "pickup_location_id": self.location.pk,
            "payment_method": "cod",
            "lines": [
                {
                    "product_id": self.product.pk,
                    "quantity": 1,
                    "selected_option_ids": [self.option.pk],
                }
            ],
        }
        serializer = OrderCreateSerializer(data=data, context={"request": self._request()})
        serializer.is_valid()
        self.assertNotIn("selected_option_ids", serializer.errors)
