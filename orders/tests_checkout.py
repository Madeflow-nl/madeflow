"""Tests for checkout: pre-filling, on_account payment, payment_term_days snapshot (G7)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Address, Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory, Product, ProductPrice, VatCategory


@override_settings(ROOT_URLCONF="shop.urls")
class CheckoutPrefillingTest(TestCase):
    """Test pre-filling of checkout form for logged-in customers."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail", defaults={"name": "Retail", "tenant": self.tenant}
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Bakker Piet",
            email="piet@bakkerij.nl",
            phone="0612345678",
        )
        Address.objects.create(
            customer=self.customer,
            kind="billing",
            company="Bakkerij Piet BV",
            first_name="Piet",
            last_name="de Bakker",
            address_1="Broodstraat 1",
            postcode="1234AB",
            city="Amsterdam",
            country="NL",
        )
        Address.objects.create(
            customer=self.customer,
            kind="shipping",
            first_name="Piet",
            last_name="de Bakker",
            address_1="Leverweg 5",
            postcode="5678CD",
            city="Rotterdam",
            country="NL",
        )
        self.user = User.objects.create_user(
            username="piet@bakkerij.nl",
            email="piet@bakkerij.nl",
            password="testpass123",
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
            payment_term_days=14,
        )

    def test_logged_in_customer_sees_prefilled_data(self) -> None:
        """Ingelogde klant ziet bekende gegevens in checkout response."""
        self.client.login(username="piet@bakkerij.nl", password="testpass123")
        response = self.client.get("/bestellen/")
        self.assertEqual(response.status_code, 200)
        ctx = response.context
        self.assertIn("initial_data_json", ctx)
        json_str = ctx["initial_data_json"]
        self.assertIn("Bakker Piet", json_str)
        self.assertIn("piet@bakkerij.nl", json_str)
        self.assertIn("0612345678", json_str)
        self.assertIn("Broodstraat 1", json_str)
        self.assertIn("Leverweg 5", json_str)

    def test_guest_no_prefilling(self) -> None:
        """Gast ziet geen pre-filled data."""
        response = self.client.get("/bestellen/")
        self.assertEqual(response.status_code, 200)
        ctx = response.context
        self.assertEqual(ctx["initial_data_json"], "{}")
        self.assertFalse(ctx["allows_on_account"])

    def test_allows_on_account_passed_to_template(self) -> None:
        """Ingelogde klant met allows_on_account ziet optie in context."""
        self.client.login(username="piet@bakkerij.nl", password="testpass123")
        response = self.client.get("/bestellen/")
        self.assertTrue(response.context["allows_on_account"])


@override_settings(ROOT_URLCONF="shop.urls")
@patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CheckoutOnAccountTest(TestCase):
    """Test on_account payment method in checkout."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail", defaults={"name": "Retail", "tenant": self.tenant}
        )
        self.vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.0900")}
        )

        # B2B category for on_account tests
        self.b2b_category = PriceCategory.objects.create(
            tenant=self.tenant,
            name="B2B",
            slug="b2b",
            display_incl_vat=False,
            allowed_payment_methods=["mollie", "on_account"],
        )

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Zuurdesem",
            sku="ZD-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("6.50")
        )
        ProductPrice.objects.create(
            product=self.product, category=self.b2b_category, price=Decimal("5.50")
        )
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="B2B Klant",
            email="b2b@test.nl",
            phone="0698765432",
            price_category=self.b2b_category,
        )
        self.user = User.objects.create_user(
            username="b2b@test.nl", email="b2b@test.nl", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
            payment_term_days=14,
        )

    def _order_payload(self, **overrides: Any) -> dict[str, Any]:
        """Standaard pickup order payload."""
        data: dict[str, Any] = {
            "customer_name": "B2B Klant",
            "customer_email": "b2b@test.nl",
            "customer_phone": "0698765432",
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "fulfilment_type": "pickup",
            "payment_method": "on_account",
            "pickup_date": "2026-03-15",
            "pickup_location_id": self.location.pk,
            "turnstile_token": "test",
            "notes": "",
        }
        data.update(overrides)
        return data

    def test_on_account_creates_order_without_mollie(
        self, _mock_turnstile: Any, _mock_date: Any
    ) -> None:
        """Ingelogd met allows_on_account: order zonder Mollie redirect."""
        api = APIClient()
        api.force_authenticate(user=self.user)
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertNotIn("checkout_url", data)
        self.assertIn("order_number", data)

    def test_checkout_rejects_invalid_payment_method(
        self, _mock_turnstile: Any, _mock_date: Any
    ) -> None:
        """Order creation rejects payment method not in effective list."""
        # Retail category only allows mollie
        self.retail.allowed_payment_methods = ["mollie"]
        self.retail.save(update_fields=["allowed_payment_methods"])
        self.customer.price_category = self.retail
        self.customer.save(update_fields=["price_category"])

        api = APIClient()
        api.force_authenticate(user=self.user)
        response = api.post(
            "/api/orders/", self._order_payload(payment_method="on_account"), format="json"
        )
        self.assertEqual(response.status_code, 400)

    def test_on_account_rejected_without_permission(
        self, _mock_turnstile: Any, _mock_date: Any
    ) -> None:
        """Ingelogd zonder allows_on_account: POST afgewezen."""
        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])

        api = APIClient()
        api.force_authenticate(user=self.user)
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertIn(response.status_code, [400, 403])

    def test_guest_on_account_rejected(self, _mock_turnstile: Any, _mock_date: Any) -> None:
        """Gast kan niet op rekening bestellen."""
        api = APIClient()
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertIn(response.status_code, [400, 403])

    def test_post_data_determines_order_not_session(
        self, _mock_turnstile: Any, _mock_date: Any
    ) -> None:
        """POST-data bepaalt de order, niet sessiedata."""
        api = APIClient()
        api.force_authenticate(user=self.user)
        payload = self._order_payload(
            customer_name="Andere Naam",
            notes="Speciaal verzoek",
        )
        response = api.post("/api/orders/", payload, format="json")
        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.notes, "Speciaal verzoek")

    def test_payment_term_days_snapshot(self, _mock_turnstile: Any, _mock_date: Any) -> None:
        """order.payment_term_days == account.payment_term_days op moment van aanmaken."""
        api = APIClient()
        api.force_authenticate(user=self.user)
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.payment_term_days, 14)

    def test_payment_term_days_snapshot_isolation(
        self, _mock_turnstile: Any, _mock_date: Any
    ) -> None:
        """Wijziging account na aanmaken raakt de order niet."""
        api = APIClient()
        api.force_authenticate(user=self.user)
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 201)
        order_number = response.json()["order_number"]

        # Account payment_term_days wijzigen na order
        self.account.payment_term_days = 30
        self.account.save(update_fields=["payment_term_days"])

        # Order snapshot ongewijzigd
        order = Order.objects.get(order_number=order_number)
        self.assertEqual(order.payment_term_days, 14)

    @patch("orders.services._order_confirmation_email.enqueue_order_confirmation_on_account")
    def test_on_account_sends_confirmation_email(
        self, mock_enqueue: Any, _mock_turnstile: Any, _mock_date: Any
    ) -> None:
        """Op rekening bestelling enqueuet de zakelijke bevestiging (queue sinds C7a-bis)."""
        api = APIClient()
        api.force_authenticate(user=self.user)
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 201)
        mock_enqueue.assert_called_once()

    def test_checkout_pickup_writes_billing_address(
        self, _mock_turnstile: Any, _mock_date: Any
    ) -> None:
        """Pickup order schrijft billing adres terug naar Customer."""
        api = APIClient()
        api.force_authenticate(user=self.user)
        payload = self._order_payload(
            billing_company="B2B BV",
            billing_address_1="Factuurstraat 1",
            billing_postcode="1234AB",
            billing_city="Utrecht",
        )
        response = api.post("/api/orders/", payload, format="json")
        self.assertEqual(response.status_code, 201)
        addr = Address.objects.get(customer=self.customer, kind="billing")
        self.assertEqual(addr.company, "B2B BV")
        self.assertEqual(addr.address_1, "Factuurstraat 1")
        self.assertFalse(Address.objects.filter(customer=self.customer, kind="shipping").exists())

    def test_checkout_delivery_writes_billing_and_shipping(
        self, _mock_turnstile: Any, _mock_date: Any
    ) -> None:
        """Delivery order schrijft billing + shipping adressen terug."""
        # Shipping fee product vereist voor delivery
        shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP-001",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=shipping_product,
            category=self.retail,
            price=Decimal("6.95"),
        )
        ProductPrice.objects.create(
            product=shipping_product,
            category=self.b2b_category,
            price=Decimal("6.95"),
        )

        api = APIClient()
        api.force_authenticate(user=self.user)
        payload = self._order_payload(
            fulfilment_type="delivery",
            payment_method="on_account",
            delivery_date="2026-03-15",
            billing_company="Hoofdkantoor BV",
            billing_address_1="Kantoorstraat 10",
            billing_postcode="5678CD",
            billing_city="Amsterdam",
            shipping_company="Magazijn",
            shipping_address_1="Leverweg 5",
            shipping_postcode="9999ZZ",
            shipping_city="Rotterdam",
        )
        payload.pop("pickup_location_id", None)
        payload.pop("pickup_date", None)
        response = api.post("/api/orders/", payload, format="json")
        self.assertEqual(response.status_code, 201)
        billing = Address.objects.get(customer=self.customer, kind="billing")
        shipping = Address.objects.get(customer=self.customer, kind="shipping")
        self.assertEqual(billing.address_1, "Kantoorstraat 10")
        self.assertEqual(shipping.address_1, "Leverweg 5")

    def test_checkout_empty_billing_does_not_create_address(
        self, _mock_turnstile: Any, _mock_date: Any
    ) -> None:
        """Checkout zonder billing-velden maakt geen Address aan."""
        api = APIClient()
        api.force_authenticate(user=self.user)
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 201)
        self.assertFalse(Address.objects.filter(customer=self.customer).exists())
