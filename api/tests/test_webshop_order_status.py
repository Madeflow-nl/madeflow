"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase, tag
from rest_framework.test import APIClient

from core.models import Tenant
from customers.models import Customer
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from payments.models import Payment
from products.models import (
    PriceCategory,
    Product,
    ProductPrice,
    VatCategory,
)


class OrderStatusEndpointTest(TestCase):
    """Tests for the order status endpoint."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)

        # Create required entities
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan de Bakker",
            email="jan@example.com",
            phone="0612345678",
        )

        # Get or create VAT category
        self.vat_category, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            name="BTW Hoog",
            defaults={"rate": Decimal("0.21")},
        )

        # Get retail price category
        self.retail_category = PriceCategory.objects.get(slug="retail")

        # Create pickup location
        self.pickup_location = PickupLocation.objects.create(
            name="Winkel Voorbeelddorp",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

        # Create product
        self.product = Product.objects.create(
            name="Volkoren",
            sku="VK01",
            is_active=True,
            vat_category=self.vat_category,
            tenant=self.tenant,
        )

        # Create product price
        ProductPrice.objects.create(
            product=self.product,
            category=self.retail_category,
            price=Decimal("3.50"),
        )

        # Create order via service
        pickup_date = date.today() + timedelta(days=1)
        lines = [OrderLineInput(product_id=self.product.pk, quantity=2)]

        self.order, self.plain_token = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="mollie",
            pickup_date=pickup_date,
            pickup_location=self.pickup_location,
            notes="Test order",
            tenant=self.tenant,
        )

    def test_order_status_happy_path(self) -> None:
        """GET with valid token returns 200 with order data."""
        response = self.client.get(f"/api/orders/{self.plain_token}/status/")
        self.assertEqual(response.status_code, 200)

        data = response.json()
        self.assertEqual(data["order_number"], self.order.order_number)
        self.assertEqual(data["status"], "pending")
        self.assertIn("items", data)
        self.assertIn("total", data)

    def test_order_status_invalid_token(self) -> None:
        """GET with invalid token returns 404."""
        response = self.client.get("/api/orders/nonsense-token/status/")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"error": "Order not found."})

    def test_order_status_no_email_in_response(self) -> None:
        """Response should not contain email or phone (PII protection)."""
        response = self.client.get(f"/api/orders/{self.plain_token}/status/")
        self.assertEqual(response.status_code, 200)

        data = response.json()
        self.assertNotIn("email", data)
        self.assertNotIn("phone", data)
        self.assertNotIn("billing_email", data)
        self.assertNotIn("billing_phone", data)

    def test_order_status_items_contain_product_info(self) -> None:
        """Response items contain product_name, quantity, total_incl_vat, image_url."""
        response = self.client.get(f"/api/orders/{self.plain_token}/status/")
        self.assertEqual(response.status_code, 200)

        data = response.json()
        self.assertEqual(len(data["items"]), 1)

        item = data["items"][0]
        self.assertEqual(item["product_name"], "Volkoren")
        self.assertEqual(item["quantity"], 2)
        self.assertIn("total_incl_vat", item)
        # image_url altijd aanwezig, leeg als product geen image heeft
        self.assertIn("image_url", item)
        self.assertEqual(item["image_url"], "")

    def test_order_status_pickup_order_has_location(self) -> None:
        """Pickup order has pickup_location set."""
        response = self.client.get(f"/api/orders/{self.plain_token}/status/")
        self.assertEqual(response.status_code, 200)

        data = response.json()
        self.assertEqual(data["pickup_location"], "Winkel Voorbeelddorp")
        self.assertIsNotNone(data["pickup_date"])

    def test_order_status_delivery_order_has_null_pickup(self) -> None:
        """Delivery order has null pickup_date and pickup_location."""
        # Create a delivery order
        delivery_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Piet Bezorger",
            email="piet@example.com",
        )
        lines = [OrderLineInput(product_id=self.product.pk, quantity=1)]

        # Create shipping product for delivery
        shipping_product = Product.objects.create(
            name="Verzendkosten",
            sku="SHIP01",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_category,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=shipping_product,
            category=self.retail_category,
            price=Decimal("5.95"),
        )

        delivery_order, delivery_token = create_order(
            customer=delivery_customer,
            lines=lines,
            fulfilment_type="delivery",
            payment_method="mollie",
            delivery_date=date(2026, 5, 1),
            shipping_address={
                "shipping_name": "Piet Bezorger",
                "shipping_address_1": "Kerkstraat 1",
                "shipping_postcode": "1234AB",
                "shipping_city": "Amsterdam",
                "shipping_country": "NL",
            },
            tenant=self.tenant,
        )

        response = self.client.get(f"/api/orders/{delivery_token}/status/")
        self.assertEqual(response.status_code, 200)

        data = response.json()
        self.assertIsNone(data["pickup_date"])
        self.assertIsNone(data["pickup_location"])

    def test_order_status_customer_first_name_only(self) -> None:
        """Response contains only customer first name."""
        response = self.client.get(f"/api/orders/{self.plain_token}/status/")
        self.assertEqual(response.status_code, 200)

        data = response.json()
        self.assertEqual(data["customer_first_name"], "Jan")

    def test_order_status_payment_status_pending(self) -> None:
        """Payment status is pending when not paid."""
        response = self.client.get(f"/api/orders/{self.plain_token}/status/")
        self.assertEqual(response.status_code, 200)

        data = response.json()
        self.assertEqual(data["payment_status"], "pending")

    def test_order_status_label_for_all_statuses(self) -> None:
        """status_label is het klantwoord (`shop.services.klant_status`), niet het bakkerswoord."""
        # Zonder cutoff-tijd geen deadline: "Besteld" is dan deterministisch.
        tenant = self.order.tenant
        tenant.cutoff_time = None
        tenant.save(update_fields=["cutoff_time"])

        response = self.client.get(f"/api/orders/{self.plain_token}/status/")
        data = response.json()
        self.assertEqual(data["status_label"], "Wacht op betaling")

        # Test a few more statuses by changing the order directly
        for status, expected_label in [
            ("processing", "Besteld"),
            ("ready_pickup", "Klaar om op te halen"),
            ("ready_shipping", "Klaar voor bezorging"),
            ("completed", "Opgehaald"),
            ("cancelled", "Geannuleerd"),
        ]:
            self.order.status = status
            self.order.save(update_fields=["status"])
            response = self.client.get(f"/api/orders/{self.plain_token}/status/")
            data = response.json()
            self.assertEqual(data["status_label"], expected_label, f"Failed for status={status}")


@tag("payment_status")
class PaymentStatusTest(TestCase):
    """Tests for OrderStatusSerializer.get_payment_status()."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan de Bakker",
            email="jan@example.com",
            phone="0612345678",
        )

        self.vat_category, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            name="BTW Hoog",
            defaults={"rate": Decimal("0.21")},
        )

        self.retail_category = PriceCategory.objects.get(slug="retail")

        self.pickup_location = PickupLocation.objects.create(
            name="Winkel Voorbeelddorp",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

        self.product = Product.objects.create(
            name="Volkoren",
            sku="VK-PAY-01",
            is_active=True,
            vat_category=self.vat_category,
            tenant=self.tenant,
        )

        ProductPrice.objects.create(
            product=self.product,
            category=self.retail_category,
            price=Decimal("3.50"),
        )

    def _create_order(self, payment_method: str) -> tuple[int, str]:
        """Create an order and return (order_id, plain_token)."""
        pickup_date = date.today() + timedelta(days=1)
        lines = [OrderLineInput(product_id=self.product.pk, quantity=1)]
        order, plain_token = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method=payment_method,
            pickup_date=pickup_date,
            pickup_location=self.pickup_location,
            notes="",
            tenant=self.tenant,
        )
        return order.pk, plain_token

    def _get_payment_status(self, token: str) -> str:
        """Fetch order status and return the payment_status field."""
        response = self.client.get(f"/api/orders/{token}/status/")
        self.assertEqual(response.status_code, 200)
        result: str = response.json()["payment_status"]
        return result

    def test_on_account_returns_on_account(self) -> None:
        """Order with payment_method='on_account' returns 'on_account'."""
        _, token = self._create_order("on_account")
        self.assertEqual(self._get_payment_status(token), "on_account")

    def test_cod_returns_cod(self) -> None:
        """Order with payment_method='cod' returns 'cod'."""
        _, token = self._create_order("cod")
        self.assertEqual(self._get_payment_status(token), "cod")

    def test_mollie_payment_paid(self) -> None:
        """Order with a paid Payment record returns 'paid'."""
        order_id, token = self._create_order("mollie")
        Payment.objects.create(
            order_id=order_id,
            amount=Decimal("3.50"),
            status="paid",
        )
        self.assertEqual(self._get_payment_status(token), "paid")

    def test_mollie_payment_pending(self) -> None:
        """Order with a pending Payment record returns 'pending'."""
        order_id, token = self._create_order("mollie")
        Payment.objects.create(
            order_id=order_id,
            amount=Decimal("3.50"),
            status="pending",
        )
        self.assertEqual(self._get_payment_status(token), "pending")

    def test_mollie_payment_failed(self) -> None:
        """Order with a failed Payment record returns 'not_paid'."""
        order_id, token = self._create_order("mollie")
        Payment.objects.create(
            order_id=order_id,
            amount=Decimal("3.50"),
            status="failed",
        )
        self.assertEqual(self._get_payment_status(token), "not_paid")

    def test_mollie_no_payment_records(self) -> None:
        """Order with payment_method='mollie' but no Payment records returns 'pending'."""
        _, token = self._create_order("mollie")
        self.assertEqual(self._get_payment_status(token), "pending")

    def test_paid_via_split_parent_returns_paid(self) -> None:
        """Split-kind (vlag aan, geen eigen Payment) geeft 'paid' i.p.v. 'pending'."""
        from orders.models import Order

        order_id, token = self._create_order("mollie")
        Order.objects.filter(pk=order_id).update(paid_via_split_parent=True)
        self.assertEqual(self._get_payment_status(token), "paid")
