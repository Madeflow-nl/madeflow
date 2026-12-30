"""Auto-gesplitst uit api/tests_order_create.py (3.2.4b, 2026-05-03)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import override_settings
from mollie.api.error import Error as MollieError

from api.tests._base import OrderCreateEndpointTestBase
from orders.models import Order
from products.models import PriceCategory, ProductPrice


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
@override_settings(MOLLIE_API_KEY="test_mock_key", SITE_URL="https://example.com")
class MolliePaymentIntegrationTests(OrderCreateEndpointTestBase):
    """Tests for Mollie payment integration in order create."""

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_mollie_payment_creates_checkout_url(
        self, mock_service_class: MagicMock, mock_turnstile: MagicMock
    ) -> None:
        """Mollie order returns checkout_url in response."""
        mock_service = MagicMock()
        mock_service_class.return_value = mock_service
        mock_payment = MagicMock()
        mock_service.create_payment.return_value = (
            mock_payment,
            "https://mollie.com/checkout/test123",
        )

        response = self.client.post(
            "/api/orders/", self._mollie_delivery_order_data(), format="json"
        )

        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertIn("checkout_url", data)
        self.assertEqual(data["checkout_url"], "https://mollie.com/checkout/test123")

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_mollie_payment_service_called_with_correct_urls(
        self, mock_service_class: MagicMock, mock_turnstile: MagicMock
    ) -> None:
        """PaymentService.create_payment called with correct redirect and webhook URLs."""
        mock_service = MagicMock()
        mock_service_class.return_value = mock_service
        mock_service.create_payment.return_value = (MagicMock(), "https://mollie.com/checkout")

        self.client.post("/api/orders/", self._mollie_delivery_order_data(), format="json")

        mock_service.create_payment.assert_called_once()
        call_kwargs = mock_service.create_payment.call_args[1]
        self.assertIn("redirect_url", call_kwargs)
        self.assertIn("webhook_url", call_kwargs)
        self.assertIn("/payments/return/", call_kwargs["redirect_url"])
        self.assertIn("/api/payments/webhook/", call_kwargs["webhook_url"])

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_mollie_error_returns_order_with_payment_error(
        self, mock_service_class: MagicMock, mock_turnstile: MagicMock
    ) -> None:
        """MollieError still creates order but returns payment_error."""
        mock_service = MagicMock()
        mock_service_class.return_value = mock_service
        mock_service.create_payment.side_effect = MollieError("API error")

        response = self.client.post(
            "/api/orders/", self._mollie_delivery_order_data(), format="json"
        )

        # Order should still be created
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertIn("order_number", data)
        self.assertIn("payment_error", data)
        self.assertNotIn("checkout_url", data)

        # Order exists in database
        order = Order.objects.get(order_number=data["order_number"])
        self.assertIsNotNone(order)

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_mollie_without_tenant_key_rejected_no_order(
        self, mock_service_class: MagicMock, mock_turnstile: MagicMock
    ) -> None:
        """Buitendeur: Mollie zonder tenant-key geeft 400, géén order, geen PaymentService."""
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        before = Order.objects.count()

        response = self.client.post(
            "/api/orders/", self._mollie_delivery_order_data(), format="json"
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())
        self.assertEqual(Order.objects.count(), before)
        mock_service_class.assert_not_called()

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_improperly_configured_returns_order_with_payment_error(
        self, mock_service_class: MagicMock, mock_turnstile: MagicMock
    ) -> None:
        """Vangnet: ImproperlyConfigured creëert order + payment_error i.p.v. een 500."""
        from django.core.exceptions import ImproperlyConfigured

        mock_service_class.side_effect = ImproperlyConfigured("geen key")

        response = self.client.post(
            "/api/orders/", self._mollie_delivery_order_data(), format="json"
        )

        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertIn("payment_error", data)
        self.assertNotIn("checkout_url", data)

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_cod_order_no_mollie_call(
        self, mock_service_class: MagicMock, mock_turnstile: MagicMock
    ) -> None:
        """COD order does not call PaymentService."""
        response = self.client.post("/api/orders/", self._pickup_order_data(), format="json")

        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertNotIn("checkout_url", data)
        self.assertNotIn("payment_error", data)
        mock_service_class.assert_not_called()

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_counter_order_no_mollie_call(
        self, mock_service_class: MagicMock, mock_turnstile: MagicMock
    ) -> None:
        """Een toonbankbestelling van buitenaf wordt geweigerd en start geen betaling."""
        response = self.client.post("/api/orders/", self._counter_order_data(), format="json")

        self.assertEqual(response.status_code, 400)
        mock_service_class.assert_not_called()


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class OnAccountSessionTests(OrderCreateEndpointTestBase):
    """Tests for on_account payment with session-authenticated wholesale user."""

    def setUp(self) -> None:
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        super().setUp()
        self.wholesale_cat = PriceCategory.objects.create(
            name="Wholesale",
            slug="wholesale",
            is_default=False,
            display_incl_vat=False,
            tenant=self.tenant,
            allowed_payment_methods=["mollie", "on_account"],
        )
        ProductPrice.objects.create(
            product=self.product, category=self.wholesale_cat, price=Decimal("3.50")
        )
        self.wholesale_user = User.objects.create_user(username="wholesale", password="testpass123")
        self.existing_customer.price_category = self.wholesale_cat
        self.existing_customer.save(update_fields=["price_category"])
        self.account = CustomerAccount.objects.create(
            user=self.wholesale_user,
            customer=self.existing_customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
            payment_term_days=14,
        )

    def test_on_account_order_with_session_succeeds(self, mock_turnstile: MagicMock) -> None:
        """Logged-in wholesale user can place on_account order via session."""
        self.client.login(username="wholesale", password="testpass123")
        data = self._pickup_order_data()
        data["payment_method"] = "on_account"
        data["customer_email"] = self.existing_customer.email
        data["customer_name"] = self.existing_customer.name

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.payment_method, "on_account")
        self.assertEqual(order.payment_term_days, 14)

    def test_on_account_delivery_uses_shipping_fallback(self, mock_turnstile: MagicMock) -> None:
        """Delivery order uses default category shipping price when wholesale has none."""
        self.wholesale_cat.allowed_payment_methods = ["mollie", "on_account"]
        self.wholesale_cat.fulfilment_mode = "pickup_and_delivery"
        self.wholesale_cat.save(update_fields=["allowed_payment_methods", "fulfilment_mode"])
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save(update_fields=["fulfilment_mode"])
        # Shipping product only has retail price, not wholesale
        self.client.login(username="wholesale", password="testpass123")
        data = {
            "customer_name": self.existing_customer.name,
            "customer_email": self.existing_customer.email,
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "fulfilment_type": "delivery",
            "payment_method": "on_account",
            "delivery_date": (date.today() + timedelta(days=7)).isoformat(),
            "shipping_name": "Test",
            "shipping_address_1": "Straat 1",
            "shipping_postcode": "1234AB",
            "shipping_city": "Amsterdam",
            "shipping_country": "NL",
        }

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        shipping_line = order.lines.filter(product=self.shipping_product).first()
        assert shipping_line is not None
        self.assertEqual(shipping_line.unit_price, Decimal("6.95"))

    def test_on_account_order_without_session_rejected(self, mock_turnstile: MagicMock) -> None:
        """Anonymous user cannot place on_account order."""
        data = self._pickup_order_data()
        data["payment_method"] = "on_account"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())
