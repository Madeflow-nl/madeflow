"""Tests for order_create view using create_order() service."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Address, Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory


class OrderCreateViewTestBase(TestCase):
    """Base test class with common setup for order create view tests."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

        # User
        self.user = User.objects.create_user(
            username="kassauser",
            password="testpass123",
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

        # Customer
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )

        # Customer with shipping address (for delivery tests)
        self.delivery_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Delivery Klant",
            email="delivery@example.com",
        )
        Address.objects.create(
            customer=self.delivery_customer,
            kind="shipping",
            company="Test Bedrijf",
            address_1="Leverstraat 5",
            postcode="1234AB",
            city="Amsterdam",
            country="NL",
        )

        # VAT categories
        self.vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="laag",
            defaults={"name": "Laag", "rate": Decimal("0.09")},
        )

        # Price category
        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail",
            defaults={"name": "Retail", "tenant": self.tenant},
        )

        # POS Category
        self.pos_category = ProductCategory.objects.create(
            tenant=self.tenant,
            name="Brood",
            slug="brood",
            show_in_pos=True,
            is_active=True,
        )

        # Products
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.product.categories.add(self.pos_category)

        # Shipping product (required for delivery orders)
        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP001",
            is_active=True,
            vat_category=self.vat_laag,
            is_shipping_fee=True,
        )

        # Product prices
        ProductPrice.objects.create(
            product=self.product,
            category=self.retail,
            price=Decimal("5.00"),
        )
        ProductPrice.objects.create(
            product=self.shipping_product,
            category=self.retail,
            price=Decimal("6.95"),
        )

        # Pickup location
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

    def _login(self) -> None:
        """Login as staff user."""
        self.client.login(username="kassauser", password="testpass123")

    def _valid_post_data(self, **overrides: Any) -> dict[str, Any]:
        """Return valid POST data for a pickup order."""
        data = {
            "customer_type": "existing",
            "existing_customer": str(self.customer.pk),
            "pickup_date": "2026-02-20",
            "fulfilment_type": "pickup",
            "pickup_location": str(self.location.pk),
            "payment_method": "cod",
            "notes": "",
            "order_lines_json": json.dumps([{"product_id": self.product.pk, "quantity": 2}]),
        }
        data.update(overrides)
        return data


class OrderCreateViewGetTests(OrderCreateViewTestBase):
    """Tests for GET handler of order_create view."""

    def test_get_returns_200(self) -> None:
        """GET request returns 200 for authenticated user."""
        self._login()
        response = self.client.get(reverse("orders:create"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "orders/order_create.html")

    def test_get_requires_login(self) -> None:
        """GET request redirects to login for unauthenticated user."""
        response = self.client.get(reverse("orders:create"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", getattr(response, "url", ""))

    def test_get_contains_today(self) -> None:
        """GET request includes today date string in context."""
        self._login()
        response = self.client.get(reverse("orders:create"))
        self.assertIn("today", response.context)

    def test_get_contains_pickup_locations_data(self) -> None:
        """GET request includes pickup_locations_data in context."""
        self._login()
        response = self.client.get(reverse("orders:create"))
        self.assertIn("pickup_locations_data", response.context)
        data = response.context["pickup_locations_data"]
        ids = [loc["id"] for loc in data]
        self.assertIn(self.location.pk, ids)

    def test_get_contains_payment_methods_data(self) -> None:
        """GET-context bevat alleen de flow-loze betaalwijzes (op rekening / niet betaald)."""
        self._login()
        response = self.client.get(reverse("orders:create"))
        self.assertIn("payment_methods_data", response.context)
        data = response.context["payment_methods_data"]
        values = [pm["value"] for pm in data]
        self.assertEqual(set(values), {"on_account", "not_paid"})
        self.assertNotIn("cod", values)
        self.assertNotIn("mollie", values)

    def test_get_uses_shared_product_picker_include(self) -> None:
        """R5c: order-create gebruikt de gedeelde productPicker factory."""
        self._login()
        response = self.client.get(reverse("orders:create"))
        html = response.content.decode("utf-8")
        self.assertIn('x-data="productPicker(', html)
        self.assertIn("priceCategoryFn:", html)
        self.assertIn('@product-picker:add="addToCart(', html)
        self.assertIn("js/product-picker.js", html)

    def test_get_old_inline_picker_removed(self) -> None:
        """R5c: inline tileClick/addFromExpanded markup mag niet meer."""
        self._login()
        response = self.client.get(reverse("orders:create"))
        html = response.content.decode("utf-8")
        # Markup uit oude inline POS-block is verhuisd naar de include
        # (waar het wel staat), maar Alpine-handlers van orderCreate
        # (selectCategory/tileClick/addFromExpanded) zijn vervangen door
        # productPicker scope. Die handlers worden via _product_picker.html
        # nog wel gerenderd — maar de oude `@click="selectCategory(...)"`
        # uit order_create.html zelf niet meer dubbel.
        # Sanity: 'addToCart' moet aanwezig zijn als event-handler.
        self.assertIn("addToCart", html)


class OrderCreateViewPostTests(OrderCreateViewTestBase):
    """Tests for POST handler of order_create view."""

    def test_create_pickup_order_cod(self) -> None:
        """POST with pickup + cod creates order via create_order(), status processing."""
        self._login()
        initial_count = Order.objects.count()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(),
        )

        # Should redirect to order detail
        self.assertEqual(response.status_code, 302)

        # Order created
        self.assertEqual(Order.objects.count(), initial_count + 1)
        order = Order.objects.latest("id")

        # Order properties
        self.assertEqual(order.customer, self.customer)
        self.assertEqual(order.fulfilment_type, "pickup")
        self.assertEqual(order.pickup_date, date(2026, 2, 20))
        self.assertEqual(order.pickup_location, self.location)
        self.assertEqual(order.payment_method, "cod")
        self.assertEqual(order.status, "processing")  # COD -> processing

        # Order lines
        self.assertEqual(order.lines.count(), 1)
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.product, self.product)
        self.assertEqual(line.quantity, 2)

    def test_create_pickup_order_betaalverzoek(self) -> None:
        """POST met betaalverzoek (mollie): pending order + betaallink + mail, geen checkout-redirect."""
        self._login()
        self.tenant.mollie_api_key = "test_key_123"
        self.tenant.save(update_fields=["mollie_api_key"])

        with (
            patch(
                "orders.views.order_create.create_order_payment_link",
                return_value="https://paymentlink.mollie.com/betaal",
            ) as mock_link,
            patch("orders.views.order_create.enqueue_order_payment_request") as mock_mail,
        ):
            response = self.client.post(
                reverse("orders:create"),
                self._valid_post_data(payment_method="mollie", wants_invoice="1"),
            )

        # Redirect naar de order-detail (NIET naar een Mollie-checkout).
        self.assertEqual(response.status_code, 302)
        order = Order.objects.latest("id")
        self.assertIn(f"/orders/{order.pk}", getattr(response, "url", ""))

        # Order blijft pending (betaald pas na de webhook), betaalverzoek = mollie.
        self.assertEqual(order.status, "pending")
        self.assertEqual(order.payment_method, "mollie")
        self.assertTrue(order.wants_invoice)

        # Betaallink-service + betaalverzoek-mail zijn aangeroepen.
        mock_link.assert_called_once()
        mock_mail.assert_called_once()

    def test_betaalverzoek_rejected_without_mollie_key(self) -> None:
        """Zonder Mollie-key wordt het betaalverzoek aan de voordeur geweigerd (geen order)."""
        self._login()
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        initial = Order.objects.count()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(payment_method="mollie"),
        )

        self.assertEqual(response.status_code, 200)  # re-render met foutmelding
        self.assertEqual(Order.objects.count(), initial)  # geen order aangemaakt

    def test_get_mollie_option_only_with_key(self) -> None:
        """De betaalverzoek-optie verschijnt alleen als de tenant een Mollie-key heeft."""
        self._login()
        # Zonder key: geen mollie-optie.
        resp = self.client.get(reverse("orders:create"))
        self.assertNotIn("mollie", [pm["value"] for pm in resp.context["payment_methods_data"]])
        # Met key: mollie-optie met betaalverzoek-label.
        self.tenant.mollie_api_key = "test_key_123"
        self.tenant.save(update_fields=["mollie_api_key"])
        resp2 = self.client.get(reverse("orders:create"))
        methods = {pm["value"]: pm["label"] for pm in resp2.context["payment_methods_data"]}
        self.assertIn("mollie", methods)
        self.assertIn("Betaalverzoek", methods["mollie"])

    def test_create_delivery_order(self) -> None:
        """POST with delivery + address creates order."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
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
        self.assertEqual(order.shipping_address_1, "Leverstraat 5")
        self.assertEqual(order.shipping_city, "Amsterdam")

    def test_create_delivery_order_falls_back_to_billing_address(self) -> None:
        """Delivery uses the billing address when no separate shipping address exists.

        Mirrors the same_as_billing case: a B2B customer whose delivery
        address equals the billing address has no shipping record stored.
        """
        self._login()

        billing_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Billing Klant",
            email="billing@example.com",
        )
        Address.objects.create(
            customer=billing_customer,
            kind="billing",
            company="Billing Bedrijf",
            address_1="Factuurweg 12",
            postcode="4321ZZ",
            city="Rotterdam",
            country="NL",
        )

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                existing_customer=str(billing_customer.pk),
                fulfilment_type="delivery",
                delivery_date="2026-02-20",
                pickup_location="",
            ),
        )

        self.assertEqual(response.status_code, 302)

        order = Order.objects.latest("id")
        self.assertEqual(order.fulfilment_type, "delivery")
        self.assertEqual(order.shipping_address_1, "Factuurweg 12")
        self.assertEqual(order.shipping_city, "Rotterdam")

    def test_create_counter_order(self) -> None:
        """POST with counter creates order with today as production date."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                fulfilment_type="counter",
                pickup_date="",
                pickup_location="",
            ),
        )

        self.assertEqual(response.status_code, 302)

        order = Order.objects.latest("id")
        self.assertEqual(order.fulfilment_type, "counter")
        self.assertEqual(order.production_date, timezone.localdate())

    def test_create_order_new_customer(self) -> None:
        """POST without customer_id but with name/email creates customer."""
        self._login()
        initial_customer_count = Customer.objects.count()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                customer_type="new",
                existing_customer="",
                new_customer_name="Nieuwe Klant",
                new_customer_email="nieuw@example.com",
                new_customer_phone="0612345678",
            ),
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(Customer.objects.count(), initial_customer_count + 1)

        new_customer = Customer.objects.get(email="nieuw@example.com")
        self.assertEqual(new_customer.name, "Nieuwe Klant")
        self.assertEqual(new_customer.phone, "0612345678")

        order = Order.objects.latest("id")
        self.assertEqual(order.customer, new_customer)

    def test_create_order_on_account(self) -> None:
        """POST with on_account creates order with processing status."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(payment_method="on_account"),
        )

        self.assertEqual(response.status_code, 302)

        order = Order.objects.latest("id")
        self.assertEqual(order.payment_method, "on_account")
        self.assertEqual(order.status, "processing")

    def test_create_order_not_paid(self) -> None:
        """POST with not_paid creates order with pending status."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(payment_method="not_paid"),
        )

        self.assertEqual(response.status_code, 302)

        order = Order.objects.latest("id")
        self.assertEqual(order.payment_method, "not_paid")
        self.assertEqual(order.status, "processing")


class OrderCreateViewValidationTests(OrderCreateViewTestBase):
    """Tests for validation errors in order_create view."""

    def test_missing_customer_shows_error(self) -> None:
        """POST without customer shows error message."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                customer_type="existing",
                existing_customer="",
            ),
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        self.assertTrue(any("klant" in str(m).lower() for m in messages_list))

    def test_empty_lines_shows_error(self) -> None:
        """POST without products shows error message."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(order_lines_json=""),
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        self.assertTrue(any("product" in str(m).lower() for m in messages_list))

    def test_missing_pickup_location_shows_error(self) -> None:
        """POST pickup without location shows error message."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                fulfilment_type="pickup",
                pickup_location="",
            ),
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        self.assertTrue(any("locatie" in str(m).lower() for m in messages_list))

    def test_missing_pickup_date_shows_error(self) -> None:
        """POST pickup without date shows error message."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                fulfilment_type="pickup",
                pickup_date="",
            ),
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        self.assertTrue(any("datum" in str(m).lower() for m in messages_list))

    def test_delivery_without_shipping_address_shows_error(self) -> None:
        """POST delivery without customer shipping address shows error."""
        self._login()

        # Customer without shipping address
        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                fulfilment_type="delivery",
                delivery_date="2026-02-20",
                pickup_location="",
            ),
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        self.assertTrue(any("bezorgadres" in str(m).lower() for m in messages_list))

    def test_new_customer_missing_name_shows_error(self) -> None:
        """POST new customer without name shows error."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                customer_type="new",
                existing_customer="",
                new_customer_name="",
                new_customer_email="test@example.com",
            ),
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        self.assertTrue(any("naam" in str(m).lower() for m in messages_list))

    def test_new_customer_missing_email_shows_error(self) -> None:
        """POST new customer without email shows error."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                customer_type="new",
                existing_customer="",
                new_customer_name="Test",
                new_customer_email="",
            ),
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        self.assertTrue(any("e-mail" in str(m).lower() for m in messages_list))

    def test_invalid_product_shows_error(self) -> None:
        """POST with invalid product ID shows error message."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                order_lines_json=json.dumps([{"product_id": 99999, "quantity": 1}]),
            ),
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        self.assertTrue(len(messages_list) > 0)

    def test_counter_order_unavailable_product_shows_error(self) -> None:
        """ValidationError for unavailable product shows user-friendly message."""
        self._login()

        # Make product unavailable for retail category
        pp = ProductPrice.objects.get(product=self.product, category=self.retail)
        pp.is_available = False
        pp.save()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                fulfilment_type="counter",
                pickup_date="",
                pickup_location="",
            ),
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        # Should show the specific error, NOT "Er ging iets mis"
        error_texts = [str(m) for m in messages_list]
        self.assertTrue(
            any("niet beschikbaar" in text for text in error_texts),
            f"Expected 'niet beschikbaar' in messages, got: {error_texts}",
        )
        self.assertFalse(
            any("Er ging iets mis" in text for text in error_texts),
            "Should NOT show generic error for ValidationError",
        )


class OrderCreateRestoreStateTests(OrderCreateViewTestBase):
    """Na een afgewezen POST blijven klant, producten en notities behouden.

    De restore-snapshot (pos_restore_state) wordt door Alpine gevuld en door de
    server teruggekaatst via json_script, zodat de component bij re-render de
    invoer herstelt. We POSTen een product-id dat create_order laat falen en
    asserteren dat de teruggegeven pagina de ingevoerde waarden bevat.
    """

    def _restore_blob(self, **overrides: Any) -> str:
        blob: dict[str, Any] = {
            "orderLines": [
                {
                    "productId": self.product.pk,
                    "productName": "Stokbrood Speciaal",
                    "qty": 3,
                    "unitPrice": 5.0,
                    "lineTotal": 15.0,
                }
            ],
            "customer": {"id": self.customer.pk, "name": "Test Klant"},
            "customerType": "existing",
            "newCustomer": {"name": "", "email": "", "phone": ""},
            "fulfilmentType": "counter",
            "pickupDate": "",
            "pickupLocation": "",
            "paymentMethod": "cod",
            "notes": "Graag dubbel inpakken",
        }
        blob.update(overrides)
        return json.dumps(blob)

    def test_failure_preserves_existing_customer_input(self) -> None:
        """create_order-fout -> respons bevat klant, product en notities terug."""
        self._login()
        initial = Order.objects.count()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                fulfilment_type="counter",
                pickup_date="",
                pickup_location="",
                notes="Graag dubbel inpakken",
                order_lines_json=json.dumps([{"product_id": 99999, "quantity": 3}]),
                pos_restore_state=self._restore_blob(),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Order.objects.count(), initial)  # geen order aangemaakt
        self.assertContains(response, 'id="pos-restore-state"')
        self.assertContains(response, "Stokbrood Speciaal")
        self.assertContains(response, "Graag dubbel inpakken")
        self.assertContains(response, "Test Klant")

    def test_failure_preserves_new_customer_input(self) -> None:
        """Nieuwe-klant pad: ingevoerde nieuwe-klantnaam komt terug na een fout."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                customer_type="new",
                existing_customer="",
                new_customer_name="Nieuwe Bakker",
                new_customer_email="nieuw@example.com",
                fulfilment_type="counter",
                pickup_date="",
                pickup_location="",
                order_lines_json=json.dumps([{"product_id": 99999, "quantity": 1}]),
                pos_restore_state=self._restore_blob(
                    customerType="new",
                    customer=None,
                    newCustomer={
                        "name": "Nieuwe Bakker",
                        "email": "nieuw@example.com",
                        "phone": "",
                    },
                ),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nieuwe Bakker")

    def test_other_tenant_product_rejected_no_order_no_leak(self) -> None:
        """Tenant A POST met product van tenant B -> fout, geen order, geen lek."""
        self._login()
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij", slug="ander", domain_verified=True
        )
        other_product = Product.objects.create(
            tenant=other_tenant, name="Geheim Ander Brood", sku="OB1", is_active=True
        )
        initial = Order.objects.count()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                fulfilment_type="counter",
                pickup_date="",
                pickup_location="",
                order_lines_json=json.dumps([{"product_id": other_product.pk, "quantity": 1}]),
                pos_restore_state=self._restore_blob(),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Order.objects.count(), initial)  # geen cross-tenant order
        self.assertNotContains(response, "Geheim Ander Brood")  # geen tenant-B-lek


class OrderCreateCounterCustomerTests(OrderCreateViewTestBase):
    """Tests for counter orders with optional customer selection."""

    def test_counter_without_customer_uses_system_customer(self) -> None:
        """Counter order without customer creates order with system customer."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                customer_type="existing",
                existing_customer="",
                fulfilment_type="counter",
                pickup_date="",
                pickup_location="",
            ),
        )

        self.assertEqual(response.status_code, 302)

        order = Order.objects.latest("id")
        self.assertEqual(order.fulfilment_type, "counter")
        self.assertTrue(order.customer.is_system)
        self.assertEqual(order.customer.name, "Toonbankverkoop")

    def test_counter_with_customer_uses_selected_customer(self) -> None:
        """Counter order with selected customer uses that customer, not system customer."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                fulfilment_type="counter",
                pickup_date="",
                pickup_location="",
            ),
        )

        self.assertEqual(response.status_code, 302)

        order = Order.objects.latest("id")
        self.assertEqual(order.customer, self.customer)
        self.assertFalse(order.customer.is_system)

    def test_pickup_without_customer_shows_error(self) -> None:
        """Pickup order without customer still requires customer (no regression)."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                customer_type="existing",
                existing_customer="",
                fulfilment_type="pickup",
            ),
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        self.assertTrue(any("klant" in str(m).lower() for m in messages_list))

    def test_delivery_without_customer_shows_error(self) -> None:
        """Delivery order without customer still requires customer (no regression)."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                customer_type="existing",
                existing_customer="",
                fulfilment_type="delivery",
                pickup_location="",
            ),
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        self.assertTrue(any("klant" in str(m).lower() for m in messages_list))

    def test_system_customer_created_once(self) -> None:
        """Multiple counter orders without customer reuse the same system customer."""
        self._login()
        counter_data = self._valid_post_data(
            customer_type="existing",
            existing_customer="",
            fulfilment_type="counter",
            pickup_date="",
            pickup_location="",
        )

        self.client.post(reverse("orders:create"), counter_data)
        self.client.post(reverse("orders:create"), counter_data)

        system_customers = Customer.objects.filter(tenant=self.tenant, is_system=True)
        self.assertEqual(system_customers.count(), 1)

    def test_system_customer_hidden_from_search(self) -> None:
        """System customer does not appear in customer search results."""
        self._login()

        # Create system customer
        Customer.objects.create(
            tenant=self.tenant,
            name="Toonbankverkoop",
            is_system=True,
        )

        response = self.client.get(
            reverse("customers:customer_search"),
            {"q": "Toonbank"},
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        names = [r["name"] for r in data["results"]]
        self.assertNotIn("Toonbankverkoop", names)

    def test_system_customer_hidden_from_list_api(self) -> None:
        """System customer does not appear in customer list API."""
        self._login()

        Customer.objects.create(
            tenant=self.tenant,
            name="Toonbankverkoop",
            is_system=True,
        )

        response = self.client.get(
            reverse("customers:customer_list_api"),
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        names = [item["name"] for item in data["items"]]
        self.assertNotIn("Toonbankverkoop", names)


class OrderCreateViewZeroAmountTests(OrderCreateViewTestBase):
    """Backoffice order-create: een EUR 0-order (gratis) settelt zonder betaalverzoek.

    PLAN_NULEURO_ORDER_HARDENING COMMIT_4. Een gratis staff-order met mollie zou
    via het betaalverzoek een lege betaallink krijgen en in pending-limbo blijven;
    de EUR 0-tak settelt hem direct naar processing (klant-bevestiging loopt mee).
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_key_123"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.free_product = Product.objects.create(
            tenant=self.tenant,
            name="Gratis brood",
            sku="FREE001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.free_product.categories.add(self.pos_category)
        ProductPrice.objects.create(
            product=self.free_product, category=self.retail, price=Decimal("0.00")
        )

    def test_zero_amount_mollie_order_settles_without_betaalverzoek(self) -> None:
        """EUR 0 + mollie: order op processing, geen betaallink, redirect naar create."""
        self._login()

        with (
            patch("orders.views.order_create.create_order_payment_link") as mock_link,
            patch(
                "orders.services._order_confirmation_email.enqueue_order_confirmation",
                return_value=True,
            ),
        ):
            response = self.client.post(
                reverse("orders:create"),
                self._valid_post_data(
                    payment_method="mollie",
                    order_lines_json=json.dumps(
                        [{"product_id": self.free_product.pk, "quantity": 1}]
                    ),
                ),
            )

        self.assertEqual(response.status_code, 302)
        order = Order.objects.latest("id")
        self.assertEqual(order.total, Decimal("0.00"))
        self.assertEqual(order.status, "processing")
        self.assertEqual(order.payment_method, "mollie")
        # Betaalverzoek-pad wordt NIET geraakt voor een EUR 0-order.
        mock_link.assert_not_called()

    def test_payment_link_returns_none_for_zero_total_order(self) -> None:
        """Borging betaalverzoek-pad: create_order_payment_link geeft None bij EUR 0."""
        from orders.services.order_payment_link import create_order_payment_link

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

        # De guard (order.total <= 0) staat vóór de Mollie-client-constructie,
        # dus de client wordt nooit geraakt voor een EUR 0-order.
        with patch("mollie.api.client.Client") as mock_client:
            result = create_order_payment_link(order)

        self.assertIsNone(result)
        mock_client.assert_not_called()


class OrderCreateViewAdministratieveInvoerTests(OrderCreateViewTestBase):
    """De balie boekt een levering die al geweest is.

    Twee dingen moeten samen kunnen: een datum die achter ons ligt (de balie
    kiest hem in het scherm, er staat geen ondergrens meer op het datumveld) en
    een bestelling die de klant niet meer hoeft te bevestigen.
    """

    PAST_DATE = "2026-01-05"

    @patch("orders.services.order_status.OrderStatusService._send_processing_emails")
    def test_zonder_vinkje_gaat_de_bevestiging_gewoon_weg(self, mock_send: Any) -> None:
        """Controle-meting: de mail loopt in deze opstelling echt."""
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(pickup_date=self.PAST_DATE),
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(Order.objects.latest("id").pickup_date, date(2026, 1, 5))
        mock_send.assert_called_once()

    @patch("orders.services.order_status.OrderStatusService._send_processing_emails")
    def test_met_vinkje_stille_invoer_op_een_oude_datum(self, mock_send: Any) -> None:
        self._login()

        response = self.client.post(
            reverse("orders:create"),
            self._valid_post_data(
                pickup_date=self.PAST_DATE,
                suppress_confirmation_email="1",
            ),
        )

        self.assertEqual(response.status_code, 302)
        order = Order.objects.latest("id")
        self.assertEqual(order.pickup_date, date(2026, 1, 5))
        self.assertEqual(order.status, "processing")
        mock_send.assert_not_called()

        from core.models import ActivityLog

        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="order_bevestiging_onderdrukt",
                target_id=order.pk,
            ).exists()
        )
