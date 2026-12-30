"""Tests for Payment model and PaymentService."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.utils import timezone
from mollie.api.error import Error as MollieError

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation
from payments.models import Payment


class PaymentModelTest(TestCase):
    """Tests for the Payment model."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            name="Test Klant",
            email="test@example.com",
            tenant=self.tenant,
        )
        self.location = PickupLocation.objects.create(
            name="Test Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )

    def test_create_payment_with_all_fields(self) -> None:
        """Payment can be created with all fields populated."""
        payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_WDqYoR5xkh",
            status="paid",
            amount=Decimal("25.00"),
            method="ideal",
            paid_at=timezone.now(),
            metadata={"description": "Order BLU-2026-0001"},
        )
        self.assertEqual(payment.order, self.order)
        self.assertEqual(payment.mollie_payment_id, "tr_WDqYoR5xkh")
        self.assertEqual(payment.status, "paid")
        self.assertEqual(payment.amount, Decimal("25.00"))
        self.assertEqual(payment.method, "ideal")
        self.assertIsNotNone(payment.paid_at)
        self.assertEqual(payment.metadata["description"], "Order BLU-2026-0001")

    def test_default_status_is_pending(self) -> None:
        """Payment default status is 'pending'."""
        payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("10.00"),
        )
        self.assertEqual(payment.status, "pending")

    def test_fk_relation_with_order(self) -> None:
        """Payment is accessible via order.payments reverse relation."""
        Payment.objects.create(
            order=self.order,
            amount=Decimal("25.00"),
        )
        self.assertEqual(self.order.payments.count(), 1)
        payment = self.order.payments.first()
        assert payment is not None
        self.assertEqual(payment.amount, Decimal("25.00"))

    def test_multiple_payments_per_order(self) -> None:
        """Order can have multiple payments (e.g., failed + retry)."""
        Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_failed_001",
            status="failed",
            amount=Decimal("25.00"),
        )
        Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_success_001",
            status="paid",
            amount=Decimal("25.00"),
        )
        self.assertEqual(self.order.payments.count(), 2)

    def test_str_representation(self) -> None:
        """__str__ shows mollie ID, amount, and status."""
        payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_ABC123",
            amount=Decimal("15.50"),
            status="pending",
        )
        self.assertEqual(str(payment), "Payment tr_ABC123 — €15.50 (pending)")

    def test_str_without_mollie_id(self) -> None:
        """__str__ shows fallback when no mollie_payment_id."""
        payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("10.00"),
        )
        self.assertEqual(str(payment), "Payment no-mollie-id — €10.00 (pending)")

    def test_unique_mollie_payment_id(self) -> None:
        """mollie_payment_id must be unique when set."""
        Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_UNIQUE_001",
            amount=Decimal("25.00"),
        )
        with self.assertRaises(IntegrityError):
            Payment.objects.create(
                order=self.order,
                mollie_payment_id="tr_UNIQUE_001",
                amount=Decimal("10.00"),
            )

    def test_null_mollie_id_allowed_multiple(self) -> None:
        """Multiple payments can have null mollie_payment_id."""
        Payment.objects.create(
            order=self.order,
            amount=Decimal("10.00"),
        )
        Payment.objects.create(
            order=self.order,
            amount=Decimal("20.00"),
        )
        self.assertEqual(self.order.payments.count(), 2)

    def test_cascade_delete_with_order(self) -> None:
        """Payments are deleted when order is deleted."""
        Payment.objects.create(
            order=self.order,
            amount=Decimal("25.00"),
        )
        order_id = self.order.id
        self.order.delete()
        self.assertEqual(Payment.objects.filter(order_id=order_id).count(), 0)

    def test_metadata_default_is_empty_dict(self) -> None:
        """metadata defaults to empty dict."""
        payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("10.00"),
        )
        self.assertEqual(payment.metadata, {})

    def test_ordering_newest_first(self) -> None:
        """Payments are ordered by -created_at (newest first)."""
        p1 = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_first",
            amount=Decimal("10.00"),
        )
        p2 = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_second",
            amount=Decimal("20.00"),
        )
        payments = list(Payment.objects.all())
        self.assertEqual(payments[0].id, p2.id)
        self.assertEqual(payments[1].id, p1.id)


class PaymentServiceTest(TestCase):
    """Tests for the PaymentService."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            name="Test Klant",
            email="test@example.com",
            tenant=self.tenant,
        )
        self.location = PickupLocation.objects.create(
            name="Test Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_create_payment_success(self, mock_client_class: MagicMock) -> None:
        """PaymentService creates Payment record and returns checkout URL."""
        # Setup mock
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_test123"
        mock_mollie_payment.checkout_url = "https://mollie.com/checkout/test123"
        mock_client.payments.create.return_value = mock_mollie_payment

        # Execute
        from payments.services import PaymentService

        service = PaymentService()
        payment, checkout_url = service.create_payment(
            order=self.order,
            redirect_url="https://example.com/return/",
            webhook_url="https://example.com/webhook/",
        )

        # Assert
        self.assertIsInstance(payment, Payment)
        self.assertEqual(payment.order, self.order)
        self.assertEqual(payment.amount, Decimal("25.00"))
        self.assertEqual(payment.mollie_payment_id, "tr_test123")
        self.assertEqual(payment.status, "pending")
        self.assertEqual(checkout_url, "https://mollie.com/checkout/test123")

        # Verify Mollie API was called correctly
        mock_client.payments.create.assert_called_once()
        call_args = mock_client.payments.create.call_args[0][0]
        self.assertEqual(call_args["amount"]["currency"], "EUR")
        self.assertEqual(call_args["amount"]["value"], "25.00")
        self.assertIn(self.order.order_number, call_args["description"])
        self.assertEqual(call_args["redirectUrl"], "https://example.com/return/")
        self.assertEqual(call_args["webhookUrl"], "https://example.com/webhook/")
        self.assertEqual(call_args["metadata"]["order_number"], self.order.order_number)

    @override_settings(MOLLIE_API_KEY="")
    def test_create_payment_no_api_key(self) -> None:
        """PaymentService raises ImproperlyConfigured when API key is empty."""
        from payments.services import PaymentService

        with self.assertRaises(ImproperlyConfigured) as cm:
            PaymentService()
        self.assertIn("MOLLIE_API_KEY", str(cm.exception))

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_create_payment_mollie_error(self, mock_client_class: MagicMock) -> None:
        """PaymentService raises MollieError when API call fails."""
        # Setup mock to raise error
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mock_client.payments.create.side_effect = MollieError("API error")

        # Execute and assert
        from payments.services import PaymentService

        service = PaymentService()
        with self.assertRaises(MollieError):
            service.create_payment(
                order=self.order,
                redirect_url="https://example.com/return/",
                webhook_url="https://example.com/webhook/",
            )

        # Payment record should still exist (created before API call)
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)
        payment = Payment.objects.get(order=self.order)
        self.assertIsNone(payment.mollie_payment_id)  # Not set due to API failure


class WebhookServiceTest(TestCase):
    """Tests for PaymentService.process_webhook."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            name="Test Klant",
            email="test@example.com",
            tenant=self.tenant,
        )
        self.location = PickupLocation.objects.create(
            name="Test Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_webhook_test",
            amount=Decimal("25.00"),
            status="pending",
        )

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_process_webhook_paid(self, mock_client_class: MagicMock) -> None:
        """process_webhook updates Payment to paid status."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_webhook_test"
        mock_mollie_payment.status = "paid"
        mock_mollie_payment.method = "ideal"
        mock_mollie_payment.paid_at = "2026-03-01T12:00:00+00:00"
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        payment = service.process_webhook("tr_webhook_test")

        self.assertEqual(payment.status, "paid")
        self.assertIsNotNone(payment.paid_at)
        self.assertEqual(payment.method, "ideal")
        self.assertEqual(payment.metadata["mollie_status"], "paid")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_process_webhook_failed(self, mock_client_class: MagicMock) -> None:
        """process_webhook updates Payment to failed status."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_webhook_test"
        mock_mollie_payment.status = "failed"
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        payment = service.process_webhook("tr_webhook_test")

        self.assertEqual(payment.status, "failed")
        self.assertIsNone(payment.paid_at)

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_process_webhook_cancelled(self, mock_client_class: MagicMock) -> None:
        """process_webhook maps Mollie 'canceled' (1 L) to our 'cancelled' (2 L's)."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_webhook_test"
        mock_mollie_payment.status = "canceled"  # Mollie uses 1 L
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        payment = service.process_webhook("tr_webhook_test")

        self.assertEqual(payment.status, "cancelled")  # We use 2 L's

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_process_webhook_expired(self, mock_client_class: MagicMock) -> None:
        """process_webhook updates Payment to expired status."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_webhook_test"
        mock_mollie_payment.status = "expired"
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        payment = service.process_webhook("tr_webhook_test")

        self.assertEqual(payment.status, "expired")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_process_webhook_idempotent(self, mock_client_class: MagicMock) -> None:
        """process_webhook is idempotent: calling twice with paid doesn't change paid_at."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_webhook_test"
        mock_mollie_payment.status = "paid"
        mock_mollie_payment.method = "ideal"
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        # First call - sets paid_at
        service = PaymentService()
        payment1 = service.process_webhook("tr_webhook_test")
        original_paid_at = payment1.paid_at

        # Second call - should not change paid_at
        payment2 = service.process_webhook("tr_webhook_test")
        self.assertEqual(payment2.paid_at, original_paid_at)

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_process_webhook_no_downgrade(self, mock_client_class: MagicMock) -> None:
        """process_webhook never downgrades from paid status."""
        # Set payment to paid first
        self.payment.status = "paid"
        self.payment.paid_at = timezone.now()
        self.payment.save()

        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        # Mollie says failed, but we should stay paid
        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_webhook_test"
        mock_mollie_payment.status = "failed"
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        payment = service.process_webhook("tr_webhook_test")

        self.assertEqual(payment.status, "paid")  # Still paid, not downgraded

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_process_webhook_unknown_payment(self, mock_client_class: MagicMock) -> None:
        """process_webhook raises Payment.DoesNotExist for unknown mollie_payment_id."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        from payments.services import PaymentService

        service = PaymentService()
        with self.assertRaises(Payment.DoesNotExist):
            service.process_webhook("tr_unknown_id")


class WebhookViewTest(TestCase):
    """Tests for the webhook view."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            name="Test Klant",
            email="test@example.com",
            tenant=self.tenant,
        )
        self.location = PickupLocation.objects.create(
            name="Test Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_view_test",
            amount=Decimal("25.00"),
            status="pending",
        )

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_webhook_returns_200_on_success(self, mock_client_class: MagicMock) -> None:
        """Webhook view returns 200 on successful processing."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_view_test"
        mock_mollie_payment.status = "paid"
        mock_mollie_payment.method = "ideal"
        mock_client.payments.get.return_value = mock_mollie_payment

        response = self.client.post(
            "/api/payments/webhook/",
            {"id": "tr_view_test"},
        )

        self.assertEqual(response.status_code, 200)

    def test_webhook_returns_200_on_error(self) -> None:
        """Webhook view returns 200 even when processing fails."""
        # Unknown payment ID - will cause error, but should still return 200
        response = self.client.post(
            "/api/payments/webhook/",
            {"id": "tr_unknown_id"},
        )

        self.assertEqual(response.status_code, 200)

    def test_webhook_requires_post(self) -> None:
        """Webhook view rejects GET requests."""
        response = self.client.get("/api/payments/webhook/")

        self.assertEqual(response.status_code, 405)


class PaymentTestViewTest(TestCase):
    """Tests for the payment test view."""

    def setUp(self) -> None:
        """Set up test data."""
        from django.contrib.auth.models import User

        # Alleen een superuser mag de testpagina zien: hij maakt echte testorders
        # op de live Mollie van de bakkerij (BakteamROOD okt 2026, BTR-2026-0022).
        self.user = User.objects.create_user(
            username="teststaff",
            password="testpass123",
            is_staff=True,
            is_superuser=True,
        )
        self.employee = User.objects.create_user(
            username="medewerker",
            password="testpass123",
            is_staff=True,
        )

    def test_test_page_requires_login(self) -> None:
        """Test page redirects to login for unauthenticated users."""
        response = self.client.get("/payments/test/")

        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)  # type: ignore[attr-defined]

    def test_test_page_get(self) -> None:
        """Test page renders for authenticated staff user."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.get("/payments/test/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Mollie Test")
        self.assertContains(response, "0,01")

    def test_test_page_weigert_niet_superuser(self) -> None:
        """Een gewone medewerker krijgt 403, ook met is_staff."""
        self.client.login(username="medewerker", password="testpass123")

        self.assertEqual(self.client.get("/payments/test/").status_code, 403)

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.views.PaymentService")
    def test_test_page_post_weigert_niet_superuser(self, mock_service_class: MagicMock) -> None:
        """POST door een niet-superuser maakt geen testorder en roept Mollie niet aan."""
        from orders.models import Order

        self.client.login(username="medewerker", password="testpass123")

        response = self.client.post("/payments/test/")

        self.assertEqual(response.status_code, 403)
        mock_service_class.assert_not_called()
        self.assertFalse(Order.objects.filter(customer__email="test@mollie.dev").exists())

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.views.PaymentService")
    def test_test_page_post_creates_order_and_redirects(
        self, mock_service_class: MagicMock
    ) -> None:
        """Test page POST creates order and redirects to checkout URL."""
        self.client.login(username="teststaff", password="testpass123")

        # Mock PaymentService
        mock_service = MagicMock()
        mock_service_class.return_value = mock_service
        mock_service.create_payment.return_value = (
            MagicMock(),  # Payment
            "https://mollie.com/checkout/test",  # checkout_url
        )

        response = self.client.post("/payments/test/")

        # Should redirect to Mollie checkout
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "https://mollie.com/checkout/test")  # type: ignore[attr-defined]

        # Order should be created
        from orders.models import Order

        order = Order.objects.filter(customer__email="test@mollie.dev").first()
        self.assertIsNotNone(order)
        assert order is not None
        self.assertEqual(order.fulfilment_type, "counter")
        self.assertEqual(order.payment_method, "mollie")

        # PaymentService.create_payment should be called
        mock_service.create_payment.assert_called_once()


class CheckPendingPaymentsTest(TestCase):
    """Tests for the check_pending_payments management command."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)
        # Het commando slaat tenants zonder eigen Mollie-key over (PaymentService
        # weigert daar te construeren), dus de test-tenant krijgt er een.
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.customer = Customer.objects.create(
            name="Test Klant",
            email="test@example.com",
            tenant=self.tenant,
        )
        self.location = PickupLocation.objects.create(
            name="Test Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_tenant_without_own_key_is_skipped(self, mock_service_class: MagicMock) -> None:
        """Zonder eigen Mollie-key kan er niets opgehaald worden: overslaan, niet falen."""
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_zonder_key",
            amount=Decimal("25.00"),
            status="pending",
        )
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=20)
        )
        mock_service_class.return_value = MagicMock()

        out = StringIO()
        call_command("check_pending_payments", stdout=out)

        mock_service_class.assert_not_called()
        self.assertIn("No pending payments", out.getvalue())

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_demo_tenant_is_skipped(self, mock_service_class: MagicMock) -> None:
        """Demo-tenants doen geen echte betalingen; nooit een Mollie-call voor ze."""
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_demo",
            amount=Decimal("25.00"),
            status="pending",
        )
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=20)
        )
        mock_service_class.return_value = MagicMock()

        call_command("check_pending_payments", stdout=StringIO())

        mock_service_class.assert_not_called()

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_command_checks_old_pending_payments(self, mock_service_class: MagicMock) -> None:
        """Command checks pending payments older than threshold."""
        # Create payment 20 minutes ago
        payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_old_pending",
            amount=Decimal("25.00"),
            status="pending",
        )
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=20)
        )

        mock_service = MagicMock()
        mock_service_class.return_value = mock_service
        mock_service.process_webhook.return_value = payment

        out = StringIO()
        call_command("check_pending_payments", stdout=out)

        mock_service.process_webhook.assert_called_once_with("tr_old_pending")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_command_skips_recent_payments(self, mock_service_class: MagicMock) -> None:
        """Command skips pending payments newer than threshold."""
        # Create payment 5 minutes ago (below default 15 min threshold)
        payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_recent_pending",
            amount=Decimal("25.00"),
            status="pending",
        )
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=5)
        )

        mock_service = MagicMock()
        mock_service_class.return_value = mock_service

        out = StringIO()
        call_command("check_pending_payments", stdout=out)

        mock_service.process_webhook.assert_not_called()

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_command_skips_paid_payments(self, mock_service_class: MagicMock) -> None:
        """Command skips payments that are already paid."""
        # Create paid payment 20 minutes ago
        payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_already_paid",
            amount=Decimal("25.00"),
            status="paid",
            paid_at=timezone.now() - timedelta(minutes=20),
        )
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=20)
        )

        mock_service = MagicMock()
        mock_service_class.return_value = mock_service

        out = StringIO()
        call_command("check_pending_payments", stdout=out)

        mock_service.process_webhook.assert_not_called()

    def _oude_pos_payment(self, mollie_id: str, status: str = "pending") -> Payment:
        """POS-betaling van 20 minuten geleden op een order die gewoon doorleeft."""
        from payments.services_terminal import POS_METHOD

        payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id=mollie_id,
            amount=Decimal("25.00"),
            method=POS_METHOD,
            status=status,
        )
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=20)
        )
        return payment

    @staticmethod
    def _mollie_open(expires_at: str | None) -> MagicMock:
        m = MagicMock()
        m.status = "open"
        m.expires_at = expires_at
        return m

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_verlopen_pos_betaling_wordt_afgesloten_op_levende_order(
        self, mock_service_class: MagicMock
    ) -> None:
        """Een verlopen pinopdracht blijft niet hangen, ook niet op een order die doorleeft.

        Dit is het gat waardoor een afhaalbestelling permanent onpinbaar bleef: die staat
        op ``ready_pickup``, dus de verweesde-opruimer (die ``cancelled``/``failed`` eist)
        raakt hem nooit.
        """
        payment = self._oude_pos_payment("tr_pos_verlopen")
        mock_service = MagicMock()
        mock_service.process_webhook.return_value = payment
        mock_service.client.payments.get.return_value = self._mollie_open(
            "2000-01-01T00:00:00+00:00"
        )
        mock_service_class.return_value = mock_service

        out = StringIO()
        call_command("check_pending_payments", stdout=out)

        payment.refresh_from_db()
        self.assertEqual(payment.status, "expired")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")  # de order blijft ongemoeid

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_nog_geldige_pos_betaling_blijft_staan(self, mock_service_class: MagicMock) -> None:
        """Een opdracht binnen zijn vervaltijd wordt met rust gelaten; de klant kan nog tikken."""
        payment = self._oude_pos_payment("tr_pos_geldig")
        mock_service = MagicMock()
        mock_service.process_webhook.return_value = payment
        mock_service.client.payments.get.return_value = self._mollie_open(
            "2099-01-01T00:00:00+00:00"
        )
        mock_service_class.return_value = mock_service

        call_command("check_pending_payments", stdout=StringIO())

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_ontbrekende_vervaltijd_telt_als_nog_geldig(
        self, mock_service_class: MagicMock
    ) -> None:
        """Misbruik: zonder leesbare vervaltijd nooit afsluiten (fail-closed)."""
        payment = self._oude_pos_payment("tr_pos_geen_vervaltijd")
        mock_service = MagicMock()
        mock_service.process_webhook.return_value = payment
        mock_service.client.payments.get.return_value = self._mollie_open(None)
        mock_service_class.return_value = mock_service

        call_command("check_pending_payments", stdout=StringIO())

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_mollie_leesfout_sluit_niets_af(self, mock_service_class: MagicMock) -> None:
        """Misbruik: een leesfout mag nooit tot lokaal afsluiten leiden."""
        from mollie.api.error import Error as MollieError

        payment = self._oude_pos_payment("tr_pos_leesfout")
        mock_service = MagicMock()
        mock_service.process_webhook.return_value = payment
        mock_service.client.payments.get.side_effect = MollieError("boom")
        mock_service_class.return_value = mock_service

        call_command("check_pending_payments", stdout=StringIO())

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_betaalde_pos_betaling_wordt_nooit_geraakt(self, mock_service_class: MagicMock) -> None:
        """Misbruik: een betaalde betaling blijft betaald, ook als de opdracht verlopen is."""
        payment = self._oude_pos_payment("tr_pos_betaald")
        mock_service = MagicMock()

        def _webhook(_mollie_id: str) -> Payment:
            payment.status = "paid"
            payment.save(update_fields=["status"])
            return payment

        mock_service.process_webhook.side_effect = _webhook
        mock_service.client.payments.get.return_value = self._mollie_open(
            "2000-01-01T00:00:00+00:00"
        )
        mock_service_class.return_value = mock_service

        call_command("check_pending_payments", stdout=StringIO())

        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_command_continues_on_error(self, mock_service_class: MagicMock) -> None:
        """Command continues processing after error on individual payment."""
        # Create two old pending payments
        payment1 = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_error_payment",
            amount=Decimal("25.00"),
            status="pending",
        )
        Payment.objects.filter(pk=payment1.pk).update(
            created_at=timezone.now() - timedelta(minutes=20)
        )

        order2 = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-02",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("30.00"),
        )
        payment2 = Payment.objects.create(
            order=order2,
            mollie_payment_id="tr_success_payment",
            amount=Decimal("30.00"),
            status="pending",
        )
        Payment.objects.filter(pk=payment2.pk).update(
            created_at=timezone.now() - timedelta(minutes=25)
        )

        mock_service = MagicMock()
        mock_service_class.return_value = mock_service
        # First call raises exception, second succeeds
        mock_service.process_webhook.side_effect = [
            Exception("API error"),
            payment2,
        ]

        out = StringIO()
        call_command("check_pending_payments", stdout=out)

        # Both should be called despite first one failing
        self.assertEqual(mock_service.process_webhook.call_count, 2)


class WebhookEmailTest(TestCase):
    """Tests for email sending on webhook status changes."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            name="Test Klant",
            email="test@example.com",
            tenant=self.tenant,
        )
        self.location = PickupLocation.objects.create(
            name="Test Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="pending",  # Order starts as pending, transitions to processing on paid
            payment_method="mollie",  # Mollie payment method
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_email_test",
            amount=Decimal("25.00"),
            status="pending",
        )

    @override_settings(MOLLIE_API_KEY="test_mock_key", SITE_URL="https://example.com")
    @patch("payments.services.MollieClient")
    @patch("orders.services._order_confirmation_email.enqueue_order_confirmation")
    @patch("orders.services._order_status_email.enqueue_new_order_notification")
    def test_paid_sends_confirmation_and_notification(
        self,
        mock_enqueue_notification: MagicMock,
        mock_enqueue_confirmation: MagicMock,
        mock_client_class: MagicMock,
    ) -> None:
        """Paid status enqueues order confirmation and sends bakery notification."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_email_test"
        mock_mollie_payment.status = "paid"
        mock_mollie_payment.method = "ideal"
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        service.process_webhook("tr_email_test")

        mock_enqueue_confirmation.assert_called_once_with(self.order)
        mock_enqueue_notification.assert_called_once_with(self.order)

    @override_settings(MOLLIE_API_KEY="test_mock_key", SITE_URL="https://example.com")
    @patch("payments.services.MollieClient")
    @patch("orders.services._order_status_email.enqueue_payment_failed")
    def test_failed_sends_payment_failed_email(
        self,
        mock_enqueue_failed: MagicMock,
        mock_client_class: MagicMock,
    ) -> None:
        """Failed status sends payment_failed email to customer."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_email_test"
        mock_mollie_payment.status = "failed"
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        service.process_webhook("tr_email_test")

        mock_enqueue_failed.assert_called_once()

    @override_settings(MOLLIE_API_KEY="test_mock_key", SITE_URL="https://example.com")
    @patch("payments.services.MollieClient")
    @patch("orders.services._order_status_email.enqueue_payment_failed")
    def test_cancelled_payment_transitions_to_failed(
        self,
        mock_enqueue_failed: MagicMock,
        mock_client_class: MagicMock,
    ) -> None:
        """Cancelled payment transitions order to failed, sends payment_failed email."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_email_test"
        mock_mollie_payment.status = "canceled"  # Mollie uses 1 L
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        service.process_webhook("tr_email_test")

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "failed")
        mock_enqueue_failed.assert_called_once()

    @override_settings(MOLLIE_API_KEY="test_mock_key", SITE_URL="https://example.com")
    @patch("payments.services.MollieClient")
    @patch("orders.services._order_status_email.enqueue_payment_failed")
    def test_expired_sends_payment_failed_email(
        self,
        mock_enqueue_failed: MagicMock,
        mock_client_class: MagicMock,
    ) -> None:
        """Expired status sends payment_failed email to customer."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_email_test"
        mock_mollie_payment.status = "expired"
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        service.process_webhook("tr_email_test")

        mock_enqueue_failed.assert_called_once()

    @override_settings(MOLLIE_API_KEY="test_mock_key", SITE_URL="https://example.com")
    @patch("payments.services.MollieClient")
    @patch("orders.services._order_confirmation_email.enqueue_order_confirmation")
    @patch("orders.services._order_status_email.enqueue_new_order_notification")
    def test_no_email_on_idempotent_call(
        self,
        mock_enqueue_notification: MagicMock,
        mock_enqueue_confirmation: MagicMock,
        mock_client_class: MagicMock,
    ) -> None:
        """No emails sent when payment is already paid (idempotent)."""
        # Set payment to already paid
        self.payment.status = "paid"
        self.payment.paid_at = timezone.now()
        self.payment.save()

        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_email_test"
        mock_mollie_payment.status = "paid"
        mock_mollie_payment.method = "ideal"
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        service.process_webhook("tr_email_test")

        # No emails should be sent
        mock_enqueue_confirmation.assert_not_called()
        mock_enqueue_notification.assert_not_called()

    @override_settings(MOLLIE_API_KEY="test_mock_key", SITE_URL="https://example.com")
    @patch("payments.services.MollieClient")
    @patch("orders.services._order_confirmation_email.enqueue_order_confirmation")
    @patch("orders.services._order_status_email.enqueue_payment_failed")
    def test_no_email_on_pending_status(
        self,
        mock_enqueue_failed: MagicMock,
        mock_enqueue_confirmation: MagicMock,
        mock_client_class: MagicMock,
    ) -> None:
        """No emails sent when status stays pending."""
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_email_test"
        mock_mollie_payment.status = "open"  # Maps to pending
        mock_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        service.process_webhook("tr_email_test")

        # No emails should be sent (pending -> pending)
        mock_enqueue_confirmation.assert_not_called()
        mock_enqueue_failed.assert_not_called()


class RefundServiceTests(TestCase):
    """Tests for PaymentService.create_refund()."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        # Tenant-key vereist voor refund-pad (COMMIT_4). PaymentService-fallback
        # naar settings.MOLLIE_API_KEY blijft voor create_payment, niet refund.
        self.tenant.mollie_api_key = "test_tenant_refund_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.customer = Customer.objects.create(
            name="Test", email="test@test.nl", tenant=self.tenant
        )
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )

    def _create_paid_payment(self) -> Payment:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("25.00"),
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
        )
        return Payment.objects.create(
            order=order,
            amount=Decimal("25.00"),
            status="paid",
            mollie_payment_id="tr_test123",
            paid_at=timezone.now(),
        )

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    def test_refund_unpaid_raises(self) -> None:
        """Cannot refund a payment that is not paid."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        payment = Payment.objects.create(order=order, amount=Decimal("10.00"), status="pending")
        from payments.services import PaymentService

        service = PaymentService()
        with self.assertRaises(ValueError) as ctx:
            service.create_refund(payment)
        self.assertIn("pending", str(ctx.exception))

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    def test_refund_without_mollie_id_raises(self) -> None:
        """Cannot refund without mollie_payment_id."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        payment = Payment.objects.create(order=order, amount=Decimal("10.00"), status="paid")
        from payments.services import PaymentService

        service = PaymentService()
        with self.assertRaises(ValueError) as ctx:
            service.create_refund(payment)
        self.assertIn("mollie_payment_id", str(ctx.exception))

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    @patch("payments.services.MollieClient")
    def test_create_refund_optie_b_keeps_payment_paid(
        self,
        mock_services_client_class: MagicMock,
        mock_refund_client_class: MagicMock,
    ) -> None:
        """COMMIT_3 (Optie B): create_refund laat Payment.status op 'paid'.

        Refund-state leeft in een Refund-record, niet in Payment.status.
        """
        from payments.models import Refund

        payment = self._create_paid_payment()

        mock_refund_client = mock_refund_client_class.return_value
        mock_mollie_payment = MagicMock()
        mock_refund = MagicMock()
        mock_refund.id = "re_create_test"
        mock_refund.status = "queued"
        mock_mollie_payment.refunds.create.return_value = mock_refund
        mock_refund_client.payments.get.return_value = mock_mollie_payment

        from payments.services import PaymentService

        service = PaymentService()
        service.client = mock_services_client_class.return_value

        result = service.create_refund(payment, reason="Klant geannuleerd")

        # Optie B: Payment.status blijft "paid", géén "refunded".
        self.assertEqual(result.status, "paid")
        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")

        # Refund-record bestaat met de Mollie-id en queued-status uit response.
        refund = Refund.objects.get(payment=payment)
        self.assertEqual(refund.mollie_refund_id, "re_create_test")
        self.assertEqual(refund.status, Refund.STATUS_QUEUED)
        self.assertEqual(refund.reason, "Klant geannuleerd")
        # Idempotency-key staat in metadata vóór de Mollie-call.
        self.assertIn("idempotency_key", refund.metadata)
        mock_mollie_payment.refunds.create.assert_called_once()

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_refund_demo_tenant_raises_without_mollie_call(
        self, mock_client_class: MagicMock
    ) -> None:
        """Demo-tenant kan nooit refunden; geen Mollie-client-call mag plaatsvinden."""
        from payments.services import PaymentService, RefundNotAllowedError

        payment = self._create_paid_payment()
        order = payment.order
        assert order is not None  # orderbetaling; Payment.order is nu nullable
        order.tenant.is_demo = True
        order.tenant.save(update_fields=["is_demo"])
        # Reload zodat payment.order.tenant.is_demo opnieuw uit DB komt.
        payment.refresh_from_db()

        mock_client = mock_client_class.return_value
        service = PaymentService()
        service.client = mock_client

        with self.assertRaises(RefundNotAllowedError):
            service.create_refund(payment, reason="Probeer demo-refund")

        mock_client.payments.get.assert_not_called()
        # Reset zodat andere tests in de class niet beïnvloed worden.
        order.tenant.is_demo = False
        order.tenant.save(update_fields=["is_demo"])


class WebhookFailedPaymentTests(TestCase):
    """Tests for failed/expired/cancelled payment webhook processing."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(name="Test", email="t@t.nl", tenant=self.tenant)

    def _create_pending_order_with_payment(
        self, mollie_payment_id: str = "tr_fail_test"
    ) -> tuple[Order, Payment]:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        payment = Payment.objects.create(
            order=order,
            amount=Decimal("10.00"),
            status="pending",
            mollie_payment_id=mollie_payment_id,
        )
        return order, payment

    def _mock_mollie(
        self, mock_client_class: MagicMock, mollie_status: str, mollie_id: str = "tr_fail_test"
    ) -> MagicMock:
        mock_client: MagicMock = mock_client_class.return_value
        mock_mollie_payment = MagicMock()
        mock_mollie_payment.status = mollie_status
        mock_mollie_payment.id = mollie_id
        mock_mollie_payment.method = None
        mock_mollie_payment.paid_at = None
        mock_client.payments.get.return_value = mock_mollie_payment
        return mock_client

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_failed_payment_transitions_order_to_failed(self, mock_client_class: MagicMock) -> None:
        """When payment fails, order transitions to failed."""
        order, _payment = self._create_pending_order_with_payment()
        mock_client = self._mock_mollie(mock_client_class, "failed")

        from payments.services import PaymentService

        service = PaymentService()
        service.client = mock_client
        service.process_webhook("tr_fail_test")

        order.refresh_from_db()
        self.assertEqual(order.status, "failed")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_failed_payment_sets_payment_failed_at(self, mock_client_class: MagicMock) -> None:
        """When payment fails, payment_failed_at is set on the order."""
        order, _payment = self._create_pending_order_with_payment()
        mock_client = self._mock_mollie(mock_client_class, "failed")

        from payments.services import PaymentService

        service = PaymentService()
        service.client = mock_client
        service.process_webhook("tr_fail_test")

        order.refresh_from_db()
        self.assertIsNotNone(order.payment_failed_at)

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_cancelled_payment_transitions_order_to_failed(
        self, mock_client_class: MagicMock
    ) -> None:
        """When payment is cancelled by customer, order transitions to failed."""
        order, _payment = self._create_pending_order_with_payment("tr_cancel_test")
        mock_client = self._mock_mollie(mock_client_class, "canceled", "tr_cancel_test")

        from payments.services import PaymentService

        service = PaymentService()
        service.client = mock_client
        service.process_webhook("tr_cancel_test")

        order.refresh_from_db()
        self.assertEqual(order.status, "failed")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_expired_payment_transitions_order_to_failed(
        self, mock_client_class: MagicMock
    ) -> None:
        """When payment expires, order transitions to failed."""
        order, _payment = self._create_pending_order_with_payment("tr_expire_test")
        mock_client = self._mock_mollie(mock_client_class, "expired", "tr_expire_test")

        from payments.services import PaymentService

        service = PaymentService()
        service.client = mock_client
        service.process_webhook("tr_expire_test")

        order.refresh_from_db()
        self.assertEqual(order.status, "failed")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    @patch("orders.services._order_status_email.enqueue")
    def test_failed_payment_sends_payment_failed_email(
        self, mock_enqueue: MagicMock, mock_client_class: MagicMock
    ) -> None:
        """When payment fails, the payment_failed email is enqueued (queue sinds C7b)."""
        order, _payment = self._create_pending_order_with_payment()
        mock_client = self._mock_mollie(mock_client_class, "failed")

        from payments.services import PaymentService

        service = PaymentService()
        service.client = mock_client
        with self.captureOnCommitCallbacks(execute=True):
            service.process_webhook("tr_fail_test")

        mock_enqueue.assert_called_once()
        self.assertEqual(mock_enqueue.call_args.kwargs["mail_type"], "payment_failed")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_repeated_failed_webhook_is_idempotent(self, mock_client_class: MagicMock) -> None:
        """Second failed webhook for same payment does nothing extra."""
        order, payment = self._create_pending_order_with_payment()
        mock_client = self._mock_mollie(mock_client_class, "failed")

        from payments.services import PaymentService

        service = PaymentService()
        service.client = mock_client

        # First call processes normally
        service.process_webhook("tr_fail_test")
        order.refresh_from_db()
        self.assertEqual(order.status, "failed")

        # Second call: payment is already failed (terminal), should be skipped
        result = service.process_webhook("tr_fail_test")
        self.assertEqual(result.status, "failed")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_terminal_status_not_overwritten(self, mock_client_class: MagicMock) -> None:
        """Payment in terminal status is never overwritten by a new webhook."""
        _order, payment = self._create_pending_order_with_payment()

        # Set payment to failed (terminal)
        payment.status = "failed"
        payment.save()

        # Mollie now says paid — should not override failed
        mock_client = self._mock_mollie(mock_client_class, "paid")

        from payments.services import PaymentService

        service = PaymentService()
        service.client = mock_client
        result = service.process_webhook("tr_fail_test")

        self.assertEqual(result.status, "failed")


class TenantMollieKeyTest(TestCase):
    """Tests for PaymentService with tenant-specific Mollie API key."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(name="Test", email="t@t.nl", tenant=self.tenant)
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )

    @patch("payments.services.MollieClient")
    def test_uses_tenant_mollie_key(self, mock_client_class: MagicMock) -> None:
        """PaymentService uses tenant.mollie_api_key when set."""
        self.tenant.mollie_api_key = "test_tenant_key_123"
        self.tenant.save()

        from payments.services import PaymentService

        service = PaymentService(tenant=self.tenant)

        mock_client_class.return_value.set_api_key.assert_called_with("test_tenant_key_123")
        self.assertIsNotNone(service.client)

    @override_settings(MOLLIE_API_KEY="test_settings_key")
    @patch("payments.services.MollieClient")
    def test_tenant_without_key_does_not_fall_back_to_settings(
        self, mock_client_class: MagicMock
    ) -> None:
        """Tenant zonder eigen key valt NIET terug op settings.MOLLIE_API_KEY (fail-closed, COMMIT_1)."""
        self.tenant.mollie_api_key = ""
        self.tenant.save()

        from payments.services import PaymentService

        with self.assertRaises(ImproperlyConfigured):
            PaymentService(tenant=self.tenant)

        # De globale key mag niet naar een tenant lekken.
        mock_client_class.return_value.set_api_key.assert_not_called()

    @override_settings(MOLLIE_API_KEY="")
    def test_no_key_raises(self) -> None:
        """PaymentService raises ImproperlyConfigured when both keys are empty."""
        self.tenant.mollie_api_key = ""
        self.tenant.save()

        from payments.services import PaymentService

        with self.assertRaises(ImproperlyConfigured):
            PaymentService(tenant=self.tenant)

    @override_settings(MOLLIE_API_KEY="test_settings_key")
    @patch("payments.services.MollieClient")
    def test_no_tenant_uses_settings_key(self, mock_client_class: MagicMock) -> None:
        """PaymentService without tenant uses settings.MOLLIE_API_KEY."""
        from payments.services import PaymentService

        PaymentService()

        mock_client_class.return_value.set_api_key.assert_called_with("test_settings_key")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_webhook_resolves_tenant(self, mock_client_class: MagicMock) -> None:
        """Webhook view resolves tenant via Payment -> Order -> tenant."""
        self.tenant.mollie_api_key = "test_tenant_webhook_key"
        self.tenant.save()

        payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_tenant_test",
            amount=Decimal("25.00"),
            status="pending",
        )

        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_mollie_payment = MagicMock()
        mock_mollie_payment.id = "tr_tenant_test"
        mock_mollie_payment.status = "paid"
        mock_mollie_payment.method = "ideal"
        mock_mollie_payment.paid_at = "2026-03-01T12:00:00+00:00"
        mock_client.payments.get.return_value = mock_mollie_payment

        response = self.client.post(
            "/api/payments/webhook/",
            {"id": "tr_tenant_test"},
        )

        self.assertEqual(response.status_code, 200)
        # Verify the tenant key was used (set_api_key called with tenant key)
        mock_client_class.return_value.set_api_key.assert_called_with("test_tenant_webhook_key")
        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")

    def test_webhook_unknown_payment_returns_200(self) -> None:
        """Webhook with unknown payment_id returns 200 (no crash)."""
        response = self.client.post(
            "/api/payments/webhook/",
            {"id": "tr_nonexistent"},
        )
        self.assertEqual(response.status_code, 200)


class OrphanPosPaymentCleanupTest(TestCase):
    """check_pending_payments sluit pinbetalingen van dode bestellingen lokaal af.

    Mollie laat een verlaten terminal-betaling eeuwig op 'open' staan, dus navragen
    helpt niet: zonder deze opruiming blijft het record voor altijd pending (prod:
    7 stuks bij een bakkerij, 11-12 juli 2026).
    """

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.customer = Customer.objects.create(
            name="Toonbank", email="toonbank@example.com", tenant=self.tenant
        )

    def _order_met_pin(self, status: str, *, minuten_oud: int = 120) -> Payment:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        payment = Payment.objects.create(
            order=order,
            mollie_payment_id=f"tr_pos_{status}_{minuten_oud}",
            amount=Decimal("5.00"),
            status="pending",
            method="pointofsale",
        )
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=minuten_oud)
        )
        return payment

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_pin_bij_geannuleerde_order_wordt_afgesloten(
        self, mock_service_class: MagicMock
    ) -> None:
        payment = self._order_met_pin("cancelled")
        mock_service_class.return_value = MagicMock()

        call_command("check_pending_payments", stdout=StringIO())

        payment.refresh_from_db()
        self.assertEqual(payment.status, "cancelled")
        # Geen Mollie-call meer nodig voor dit record.
        mock_service_class.assert_not_called()

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_pin_bij_mislukte_order_wordt_afgesloten(self, mock_service_class: MagicMock) -> None:
        payment = self._order_met_pin("failed")
        mock_service_class.return_value = MagicMock()

        call_command("check_pending_payments", stdout=StringIO())

        payment.refresh_from_db()
        self.assertEqual(payment.status, "cancelled")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_pin_bij_levende_order_blijft_staan(self, mock_service_class: MagicMock) -> None:
        """Een lopende bestelling mag de kassier nog afronden op het apparaat."""
        payment = self._order_met_pin("processing")
        mock_service = MagicMock()
        mock_service_class.return_value = mock_service
        mock_service.process_webhook.return_value = payment

        call_command("check_pending_payments", stdout=StringIO())

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_betaalde_pin_wordt_nooit_aangeraakt(self, mock_service_class: MagicMock) -> None:
        payment = self._order_met_pin("cancelled")
        payment.status = "paid"
        payment.save(update_fields=["status"])
        mock_service_class.return_value = MagicMock()

        call_command("check_pending_payments", stdout=StringIO())

        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.management.commands.check_pending_payments.PaymentService")
    def test_verse_pin_blijft_binnen_de_drempel_staan(self, mock_service_class: MagicMock) -> None:
        """Net gestart en al geannuleerd: nog geen opruiming, de drempel geldt ook hier."""
        payment = self._order_met_pin("cancelled", minuten_oud=2)
        mock_service_class.return_value = MagicMock()

        call_command("check_pending_payments", stdout=StringIO())

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
