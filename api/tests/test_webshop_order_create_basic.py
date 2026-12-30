"""Auto-gesplitst uit api/tests_order_create.py (3.2.4b, 2026-05-03)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.test import override_settings

from api.tests._base import OrderCreateEndpointTestBase
from customers.models import Customer
from orders.models import Order


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CreatePickupOrderTests(OrderCreateEndpointTestBase):
    """Tests for creating pickup orders."""

    def test_create_pickup_order_201(self, mock_turnstile: MagicMock) -> None:
        """POST with valid pickup data returns 201."""
        response = self.client.post("/api/orders/", self._pickup_order_data(), format="json")

        self.assertEqual(response.status_code, 201)
        data = response.json()
        order = Order.objects.get(order_number=data["order_number"])
        self.assertEqual(data["order_id"], order.id)
        self.assertIn("order_number", data)
        self.assertIn("tracking_token", data)
        self.assertIn("total", data)
        self.assertTrue(data["order_number"].startswith("BLU-"))

    def test_response_contains_tracking_token(self, mock_turnstile: MagicMock) -> None:
        """Response contains a valid tracking token."""
        response = self.client.post("/api/orders/", self._pickup_order_data(), format="json")

        data = response.json()
        self.assertIsNotNone(data["tracking_token"])
        self.assertGreater(len(data["tracking_token"]), 20)  # UUID is 36 chars

    def test_response_contains_order_number(self, mock_turnstile: MagicMock) -> None:
        """Response contains order number."""
        response = self.client.post("/api/orders/", self._pickup_order_data(), format="json")

        data = response.json()
        self.assertTrue(data["order_number"].startswith("BLU-"))

    def test_idempotency_replay_contains_order_id(self, mock_turnstile: MagicMock) -> None:
        """Tweede submit met dezelfde key geeft dezelfde order-id terug."""
        data = self._pickup_order_data()
        data["idempotency_key"] = str(uuid4())

        first = self.client.post("/api/orders/", data, format="json")
        second = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["order_id"], first.json()["order_id"])
        self.assertEqual(second.json()["order_number"], first.json()["order_number"])


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CreateDeliveryOrderTests(OrderCreateEndpointTestBase):
    """Tests for creating delivery orders."""

    def test_create_delivery_order_201(self, mock_turnstile: MagicMock) -> None:
        """POST with shipping address returns 201."""
        response = self.client.post("/api/orders/", self._delivery_order_data(), format="json")

        self.assertEqual(response.status_code, 201)

    def test_delivery_adds_shipping_line(self, mock_turnstile: MagicMock) -> None:
        """Delivery order includes shipping fee line."""
        response = self.client.post("/api/orders/", self._delivery_order_data(), format="json")

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.lines.count(), 2)  # product + shipping
        self.assertTrue(order.lines.filter(product__is_shipping_fee=True).exists())

    def test_bezorgen_met_betalen_bij_afhalen_geweigerd(self, mock_turnstile: MagicMock) -> None:
        """Bij bezorgen of post is er geen moment om te innen: geen order zonder betaling."""
        data = self._delivery_order_data()
        data["payment_method"] = "cod"
        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.filter(customer__email="bezorg@example.com").exists())


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CreateCounterOrderTests(OrderCreateEndpointTestBase):
    """De openbare webshop neemt geen toonbankbestelling aan."""

    def test_toonbankbestelling_van_buitenaf_geweigerd(self, mock_turnstile: MagicMock) -> None:
        """Besteltype counter slaat beschikbaarheid en capaciteit over; de webshop weigert het."""
        response = self.client.post("/api/orders/", self._counter_order_data(), format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("fulfilment_type", response.json())
        self.assertFalse(Order.objects.filter(customer__email="balie@example.com").exists())


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CustomerHandlingTests(OrderCreateEndpointTestBase):
    """Tests for customer matching and creation."""

    def test_existing_customer_matched_by_email(self, mock_turnstile: MagicMock) -> None:
        """POST with existing email uses existing customer."""
        data = self._pickup_order_data()
        data["customer_email"] = self.existing_customer.email
        initial_count = Customer.objects.count()

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Customer.objects.count(), initial_count)  # No new customer

        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.customer, self.existing_customer)

    def test_new_customer_created(self, mock_turnstile: MagicMock) -> None:
        """POST with new email creates new customer."""
        data = self._pickup_order_data()
        data["customer_email"] = "nieuw@example.com"
        data["customer_name"] = "Nieuwe Klant"
        initial_count = Customer.objects.count()

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Customer.objects.count(), initial_count + 1)

        new_customer = Customer.objects.get(email="nieuw@example.com")
        self.assertEqual(new_customer.name, "Nieuwe Klant")

    def test_existing_customer_matched_case_insensitive(self, mock_turnstile: MagicMock) -> None:
        """POST met andere email-casing matcht bestaande customer (geen IntegrityError).

        Regression voor Sentry IntegrityError 772e4e68: de DB unique constraint is
        Lower(email), maar de lookup deed exact-match. Bij casing-verschil leverde dat
        een 500 op via duplicate key violation.
        """
        Customer.objects.create(
            tenant=self.tenant,
            name="Mixed Case",
            email="MixedCase@Example.com",
            phone="0612345678",
        )
        data = self._pickup_order_data()
        data["customer_email"] = "mixedcase@example.com"
        initial_count = Customer.objects.count()

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Customer.objects.count(), initial_count)


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class ValidationTests(OrderCreateEndpointTestBase):
    """Tests for validation errors."""

    def test_missing_lines_400(self, mock_turnstile: MagicMock) -> None:
        """Empty lines returns 400."""
        data = self._pickup_order_data()
        data["lines"] = []

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)

    def test_pickup_without_date_400(self, mock_turnstile: MagicMock) -> None:
        """Pickup without pickup_date returns 400."""
        data = self._pickup_order_data()
        del data["pickup_date"]

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)

    def test_pickup_without_location_400(self, mock_turnstile: MagicMock) -> None:
        """Pickup without pickup_location_id returns 400."""
        data = self._pickup_order_data()
        del data["pickup_location_id"]

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)

    def test_delivery_without_address_400(self, mock_turnstile: MagicMock) -> None:
        """Delivery without address returns 400."""
        data = self._delivery_order_data()
        del data["shipping_address_1"]

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)

    def test_delivery_without_city_400(self, mock_turnstile: MagicMock) -> None:
        """Delivery without city returns 400."""
        data = self._delivery_order_data()
        del data["shipping_city"]

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)

    def test_invalid_product_id_400(self, mock_turnstile: MagicMock) -> None:
        """Non-existent product returns 400."""
        data = self._pickup_order_data()
        data["lines"] = [{"product_id": 99999, "quantity": 1}]

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_invalid_pickup_location_400(self, mock_turnstile: MagicMock) -> None:
        """Non-existent pickup location returns 400."""
        data = self._pickup_order_data()
        data["pickup_location_id"] = 99999

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())


class TurnstileTests(OrderCreateEndpointTestBase):
    """Tests for Turnstile verification."""

    @override_settings(TURNSTILE_SECRET_KEY="test-secret-key")
    @patch("api.turnstile.requests.post")
    def test_turnstile_rejected_403(self, mock_post: MagicMock) -> None:
        """Turnstile rejection returns 403."""
        mock_post.return_value.json.return_value = {"success": False}

        data = self._pickup_order_data()
        data["turnstile_token"] = "invalid-token"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 403)
        self.assertIn("error", response.json())

    @patch("api.views.webshop_order.verify_turnstile", return_value=True)
    def test_turnstile_skipped_without_key(self, mock_turnstile: MagicMock) -> None:
        """Without TURNSTILE_SECRET_KEY, order is created."""
        # Default: no TURNSTILE_SECRET_KEY in test settings
        response = self.client.post("/api/orders/", self._pickup_order_data(), format="json")

        self.assertEqual(response.status_code, 201)

    @override_settings(TURNSTILE_SECRET_KEY="test-secret-key")
    @patch("api.turnstile.requests.post")
    def test_turnstile_accepted_creates_order(self, mock_post: MagicMock) -> None:
        """Valid Turnstile token allows order creation."""
        mock_post.return_value.json.return_value = {"success": True}

        data = self._pickup_order_data()
        data["turnstile_token"] = "valid-token"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class PriceCategoryFallbackTests(OrderCreateEndpointTestBase):
    """Characterization van het fallback-randje wanneer geen default-prijscategorie bestaat.

    Zonder ``is_default=True``-categorie valt de view terug op de slug-string ``"retail"``
    en op ``effective_methods = ["mollie"]`` (``webshop_order.py:128-132,148-162``). Dit
    anker bewijst dat het samenvouwen van de dubbele prijscategorie-resolutie in een latere
    commit exact hetzelfde blijft: mollie mag door, elke andere betaalwijze krijgt een 400.
    """

    def setUp(self) -> None:
        super().setUp()
        # Enige default-categorie uitzetten (niet deleten) zodat de fallback-tak vuurt.
        self.retail.is_default = False
        self.retail.save(update_fields=["is_default"])

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_mollie_passes_via_retail_fallback(
        self, mock_service_class: MagicMock, mock_turnstile: MagicMock
    ) -> None:
        """Zonder default-categorie gaat een mollie-order door (slug + methods vallen terug)."""
        mock_service_class.return_value.create_payment.return_value = (
            MagicMock(),
            "https://mollie.com/checkout/fallback",
        )
        data = self._mollie_delivery_order_data()

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
        # Slug-fallback "retail" bewijzen via de gebruikte prijs: de productregel krijgt
        # de retail-prijs (5.00) uit _base; Order zelf bewaart de categorie niet.
        order = Order.objects.get(order_number=response.json()["order_number"])
        product_line = order.lines.get(product=self.product)
        self.assertEqual(product_line.unit_price, Decimal("5.00"))

    def test_non_mollie_method_rejected_in_fallback(self, mock_turnstile: MagicMock) -> None:
        """Fallback-methods zijn alleen ``["mollie"]``: een cod-order krijgt een 400."""
        data = self._pickup_order_data()
        data["payment_method"] = "cod"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class OrderCreateQuerySnapshotTests(OrderCreateEndpointTestBase):
    """Query-foto van het create-pad: characterization-anker voor de extractie-commits.

    Het getal in ``assertNumQueries`` is geen norm maar een foto van de huidige
    query-count op de hot path (kale cod-pickup, 1 product). Wijkt het af na een
    extractie-commit, dan is dat een signaal om te kijken of er een N+1 is bijgekomen
    of verdwenen, niet een harde eis.
    """

    def test_cod_pickup_query_count_snapshot(self, mock_turnstile: MagicMock) -> None:
        """Kale succesvolle cod-order raakt een vast aantal queries (foto, geen norm)."""
        # 39 = gemeten foto op 2026-08-19 (kale cod-pickup, 1 product). Geen norm; als een
        # extractie-commit dit verandert, controleer of een N+1 is bijgekomen/verdwenen.
        # COMMIT_4 zakte 39 -> 38: de dubbele default-prijscategorie-lookup is samengevouwen.
        # R1-adresgrendel steeg 38 -> 39: de gast-checkout checkt eerst of er al een
        # adres staat voordat hij er een schrijft (docs/audit/REDTEAM_2026-08-19.md).
        # 39 -> 41 op 23 sep 2026: een boeking betaal je vooraf; bij cod kijken buitendeur
        # en vangnet of er een boeking in zit (orders/services/boeking.py, 1 query per laag).
        # 41 -> 43 op 14 okt 2026: recepten per mail: buitendeur en vangnet kijken of er een digitaal
        # product in zit (orders/services/digitaal.py, 1 query per laag).
        # +1 op 14 okt 2026 (COMMIT_07): bij verwerken kijkt de order of er recepten
        # per mail in zitten (orders/services/recept_mail.py, 1 query).
        with self.assertNumQueries(44):
            response = self.client.post("/api/orders/", self._pickup_order_data(), format="json")
        self.assertEqual(response.status_code, 201)


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class LocationExcludedPaymentMethodTests(OrderCreateEndpointTestBase):
    """Tests for location-based payment method exclusion in order create."""

    def test_excluded_payment_method_rejected(self, mock_turnstile: MagicMock) -> None:
        """Order with payment method excluded by location returns 400."""
        self.location.excluded_payment_methods = ["cod"]
        self.location.save(update_fields=["excluded_payment_methods"])

        data = self._pickup_order_data()
        data["payment_method"] = "cod"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_non_excluded_payment_method_accepted(self, mock_turnstile: MagicMock) -> None:
        """Order with non-excluded payment method succeeds."""
        self.location.excluded_payment_methods = ["on_account"]
        self.location.save(update_fields=["excluded_payment_methods"])

        data = self._pickup_order_data()
        data["payment_method"] = "cod"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_delivery_ignores_location_exclusion(
        self, mock_service_class: MagicMock, mock_turnstile: MagicMock
    ) -> None:
        """Delivery order has no pickup_location, so no exclusion applied."""
        mock_service = MagicMock()
        mock_service_class.return_value = mock_service
        mock_service.create_payment.return_value = (MagicMock(), "https://mollie.com/checkout")

        data = self._delivery_order_data()
        data["payment_method"] = "mollie"

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
