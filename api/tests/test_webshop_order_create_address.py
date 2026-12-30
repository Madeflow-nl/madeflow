"""Auto-gesplitst uit api/tests_order_create.py (3.2.4b, 2026-05-03)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from api.tests._base import OrderCreateEndpointTestBase
from customers.models import Customer
from orders.models import Order


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class BillingShippingAddressTests(OrderCreateEndpointTestBase):
    """Tests for billing/shipping address handling."""

    def test_delivery_without_billing_copies_shipping_to_billing(
        self, mock_turnstile: MagicMock
    ) -> None:
        """Delivery without billing fields copies shipping to billing."""
        data = self._delivery_order_data()
        # No billing fields in data

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.billing_address_1, data["shipping_address_1"])
        self.assertEqual(order.billing_postcode, data["shipping_postcode"])
        self.assertEqual(order.billing_city, data["shipping_city"])
        self.assertEqual(order.billing_name, data["shipping_name"])

    def test_delivery_with_billing_keeps_both_separate(self, mock_turnstile: MagicMock) -> None:
        """Delivery with billing fields keeps billing and shipping separate."""
        data = self._delivery_order_data()
        data["billing_name"] = "Factuur Naam"
        data["billing_company"] = "Factuur BV"
        data["billing_address_1"] = "Factuurstraat 99"
        data["billing_postcode"] = "9999ZZ"
        data["billing_city"] = "Factuurstad"
        data["billing_country"] = "NL"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        # Billing should be from billing fields
        self.assertEqual(order.billing_name, "Factuur Naam")
        self.assertEqual(order.billing_company, "Factuur BV")
        self.assertEqual(order.billing_address_1, "Factuurstraat 99")
        self.assertEqual(order.billing_city, "Factuurstad")
        # Shipping should be from shipping fields
        self.assertEqual(order.shipping_address_1, data["shipping_address_1"])
        self.assertEqual(order.shipping_city, data["shipping_city"])
        self.assertNotEqual(order.billing_address_1, order.shipping_address_1)

    def test_pickup_without_billing_has_name_and_email(self, mock_turnstile: MagicMock) -> None:
        """Pickup without billing fields has billing_name = customer_name."""
        data = self._pickup_order_data()

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.billing_name, data["customer_name"])
        self.assertEqual(order.billing_email, data["customer_email"])
        self.assertEqual(order.billing_address_1, "")

    def test_pickup_with_billing_stores_billing_address(self, mock_turnstile: MagicMock) -> None:
        """Pickup with billing fields stores billing address."""
        data = self._pickup_order_data()
        data["billing_name"] = "Factuur Naam"
        data["billing_company"] = "Factuur BV"
        data["billing_address_1"] = "Factuurstraat 99"
        data["billing_postcode"] = "9999ZZ"
        data["billing_city"] = "Factuurstad"
        data["billing_country"] = "NL"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.billing_name, "Factuur Naam")
        self.assertEqual(order.billing_address_1, "Factuurstraat 99")
        self.assertEqual(order.billing_city, "Factuurstad")

    def test_billing_name_defaults_to_customer_name(self, mock_turnstile: MagicMock) -> None:
        """billing_name defaults to customer_name when not provided."""
        data = self._pickup_order_data()
        # No billing_name in data

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.billing_name, data["customer_name"])

    def test_customer_phone_required(self, mock_turnstile: MagicMock) -> None:
        """POST without customer_phone returns 400."""
        data = self._pickup_order_data()
        del data["customer_phone"]

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)

    def test_shipping_company_stored(self, mock_turnstile: MagicMock) -> None:
        """shipping_company is stored on order."""
        data = self._delivery_order_data()
        data["shipping_company"] = "Bezorg BV"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.shipping_company, "Bezorg BV")

    def test_billing_vat_id_stored(self, mock_turnstile: MagicMock) -> None:
        """billing_vat_id is stored on order."""
        data = self._pickup_order_data()
        data["billing_vat_id"] = "NL123456789B01"
        data["billing_address_1"] = "Factuurstraat 1"
        data["billing_city"] = "Factuurstad"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.billing_vat_id, "NL123456789B01")

    def test_billing_kvk_number_stored(self, mock_turnstile: MagicMock) -> None:
        """billing_kvk_number is stored on order."""
        data = self._delivery_order_data()
        data["billing_kvk_number"] = "12345678"
        data["billing_address_1"] = "Factuurstraat 1"
        data["billing_city"] = "Factuurstad"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.billing_kvk_number, "12345678")

    def test_billing_vat_id_optional(self, mock_turnstile: MagicMock) -> None:
        """billing_vat_id is optional, empty when not provided."""
        data = self._pickup_order_data()
        # No billing_vat_id in data

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.billing_vat_id, "")


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CompanyFieldsWritebackTests(OrderCreateEndpointTestBase):
    """Tests for checkout writeback of company fields to Customer."""

    def test_writeback_company_fields_new_customer(self, mock_turnstile: MagicMock) -> None:
        """Checkout met billing_company vult een nieuw aangemaakte Customer."""
        data = self._pickup_order_data()
        data["billing_company"] = "Webshop BV"
        data["billing_vat_id"] = "NL111111111B01"
        data["billing_kvk_number"] = "11111111"

        self.client.post("/api/orders/", data, format="json")

        customer = Customer.objects.get(tenant=self.tenant, email=data["customer_email"])
        self.assertEqual(customer.company_name, "Webshop BV")
        self.assertEqual(customer.vat_id, "NL111111111B01")
        self.assertEqual(customer.kvk_number, "11111111")

    def test_guest_does_not_write_to_existing_customer(self, mock_turnstile: MagicMock) -> None:
        """M-04: een anonieme checkout op een bestaand e-mailadres vult dat record niet."""
        data = self._pickup_order_data()
        data["customer_email"] = self.existing_customer.email
        data["customer_name"] = self.existing_customer.name
        data["billing_company"] = "Webshop BV"
        data["billing_vat_id"] = "NL111111111B01"
        data["billing_kvk_number"] = "11111111"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        self.existing_customer.refresh_from_db()
        self.assertEqual(self.existing_customer.company_name, "")
        self.assertEqual(self.existing_customer.vat_id, "")
        self.assertEqual(self.existing_customer.kvk_number, "")
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.billing_company, "Webshop BV")

    def test_writeback_does_not_overwrite_existing(self, mock_turnstile: MagicMock) -> None:
        """Checkout met billing_company overschrijft bestaande Customer.company_name niet."""
        self.existing_customer.company_name = "Origineel BV"
        self.existing_customer.vat_id = "NL999999999B01"
        self.existing_customer.save()

        data = self._pickup_order_data()
        data["customer_email"] = self.existing_customer.email
        data["customer_name"] = self.existing_customer.name
        data["billing_company"] = "Nieuw BV"
        data["billing_vat_id"] = "NL222222222B01"

        self.client.post("/api/orders/", data, format="json")

        self.existing_customer.refresh_from_db()
        self.assertEqual(self.existing_customer.company_name, "Origineel BV")
        self.assertEqual(self.existing_customer.vat_id, "NL999999999B01")

    def test_writeback_without_company_leaves_customer_unchanged(
        self, mock_turnstile: MagicMock
    ) -> None:
        """Checkout zonder billing_company laat Customer.company_name leeg."""
        data = self._pickup_order_data()
        data["customer_email"] = self.existing_customer.email
        data["customer_name"] = self.existing_customer.name

        self.client.post("/api/orders/", data, format="json")

        self.existing_customer.refresh_from_db()
        self.assertEqual(self.existing_customer.company_name, "")
