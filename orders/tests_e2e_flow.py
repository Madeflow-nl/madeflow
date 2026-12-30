"""
End-to-end order flow integration tests.

These tests verify the critical revenue path: order creation -> payment ->
status update -> email notifications. Each test exercises at least two services
to prove the chain works as a whole.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core import mail
from django.test import TestCase, override_settings

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderStatusLog, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from payments.services import PaymentService
from products.models import PriceCategory, Product, ProductPrice, VatCategory


class E2EOrderFlowTestBase(TestCase):
    """Base class with common setup for end-to-end order flow tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="klant@example.com",
        )

        self.vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.0900")}
        )
        self.vat_hoog, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="hoog", defaults={"name": "Hoog", "rate": Decimal("0.2100")}
        )

        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail", tenant=self.tenant, defaults={"name": "Retail"}
        )

        self.product1 = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="E2E-BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.product2 = Product.objects.create(
            tenant=self.tenant,
            name="Taart",
            sku="E2E-TRT001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="E2E-SHIP001",
            is_active=True,
            vat_category=self.vat_hoog,
            is_shipping_fee=True,
        )

        ProductPrice.objects.create(
            product=self.product1, category=self.retail, price=Decimal("5.00")
        )
        ProductPrice.objects.create(
            product=self.product2, category=self.retail, price=Decimal("25.00")
        )
        ProductPrice.objects.create(
            product=self.shipping_product, category=self.retail, price=Decimal("6.95")
        )

        self.location = PickupLocation.objects.create(
            name="E2E Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

        self.shipping_address = {
            "billing_name": "Jan Jansen",
            "billing_email": "jan@example.com",
            "billing_phone": "0612345678",
            "billing_address_1": "Hoofdstraat 1",
            "billing_postcode": "1234AB",
            "billing_city": "Amsterdam",
            "billing_country": "NL",
            "shipping_name": "Jan Jansen",
            "shipping_address_1": "Hoofdstraat 1",
            "shipping_postcode": "1234AB",
            "shipping_city": "Amsterdam",
            "shipping_country": "NL",
        }

        mail.outbox.clear()

    def _create_pickup_order_cod(self) -> tuple[Order, str]:
        """Helper: create a pickup order with COD payment."""
        lines = [
            OrderLineInput(product_id=self.product1.pk, quantity=2),
            OrderLineInput(product_id=self.product2.pk, quantity=1),
        ]
        return create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )

    def _create_mollie_order(self) -> tuple[Order, str]:
        """Helper: create a pickup order with Mollie payment."""
        lines = [
            OrderLineInput(product_id=self.product1.pk, quantity=2),
            OrderLineInput(product_id=self.product2.pk, quantity=1),
        ]
        return create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="mollie",
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )

    def _create_payment_service_with_mock(self) -> PaymentService:
        """Create a PaymentService with a mocked Mollie client."""
        with patch.object(PaymentService, "__init__", lambda self: None):
            service = PaymentService()
        service.client = MagicMock()
        return service

    def _mock_mollie_create(self, service: PaymentService, mollie_id: str = "tr_test123") -> None:
        """Configure mock for Mollie payments.create()."""
        mock_payment = MagicMock()
        mock_payment.id = mollie_id
        mock_payment.checkout_url = "https://mollie.com/checkout/test"
        service.client.payments.create.return_value = mock_payment  # type: ignore[attr-defined]

    def _mock_mollie_get(
        self,
        service: PaymentService,
        status: str,
        mollie_id: str = "tr_test123",
    ) -> None:
        """Configure mock for Mollie payments.get() webhook verification."""
        mock_get = MagicMock()
        mock_get.status = status
        mock_get.id = mollie_id
        mock_get.method = "ideal"
        mock_get.paid_at = "2026-02-21T10:00:00+00:00"
        service.client.payments.get.return_value = mock_get  # type: ignore[attr-defined]


class TestPickupOrderCodHappyPath(E2EOrderFlowTestBase):
    """Pickup order with cash payment: full happy path."""

    def test_pickup_order_cod_happy_path(self) -> None:
        """COD pickup order starts in 'processing', has correct fields, lines, and totals."""
        order, token = self._create_pickup_order_cod()

        # Status: COD starts directly in processing
        self.assertEqual(order.status, "processing")

        # Core fields
        self.assertIsNotNone(order.order_number)
        self.assertIsNotNone(order.tracking_token_hash)
        self.assertEqual(order.production_date, date(2026, 3, 15))

        # Order lines correct
        lines = list(order.lines.select_related("product").order_by("id"))
        self.assertEqual(len(lines), 2)

        brood_line = next(ol for ol in lines if ol.product and ol.product.name == "Brood")
        self.assertEqual(brood_line.quantity, 2)
        assert brood_line.total_price is not None
        assert brood_line.total_tax is not None
        self.assertGreater(brood_line.total_price, Decimal("0"))
        self.assertGreater(brood_line.total_tax, Decimal("0"))

        taart_line = next(ol for ol in lines if ol.product and ol.product.name == "Taart")
        self.assertEqual(taart_line.quantity, 1)

        # Total = sum of (line.total_price + line.total_tax) for all lines
        expected_total = sum(
            (ol.total_price or Decimal("0")) + (ol.total_tax or Decimal("0")) for ol in lines
        )
        self.assertEqual(order.total, expected_total)

        # OrderStatusLog created
        log = OrderStatusLog.objects.filter(order=order).first()
        self.assertIsNotNone(log)
        assert log is not None
        self.assertEqual(log.new_status, "processing")


class TestDeliveryOrderCodHappyPath(E2EOrderFlowTestBase):
    """Delivery order with cash payment: shipping line added, address saved."""

    def test_delivery_order_cod_happy_path(self) -> None:
        """COD delivery order has shipping line, correct address, and production_date derived."""
        lines = [
            OrderLineInput(product_id=self.product1.pk, quantity=1),
        ]
        order, token = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="delivery",
            payment_method="cod",
            delivery_date=date(2026, 5, 1),
            shipping_address=self.shipping_address,
            tenant=self.tenant,
        )

        # Status
        self.assertEqual(order.status, "processing")

        # Production date is derived from delivery_date - production_lead_days
        self.assertEqual(order.delivery_date, date(2026, 5, 1))
        self.assertIsNotNone(order.production_date)

        # Shipping address fields saved
        self.assertEqual(order.billing_name, "Jan Jansen")
        self.assertEqual(order.billing_city, "Amsterdam")
        self.assertEqual(order.shipping_name, "Jan Jansen")
        self.assertEqual(order.shipping_postcode, "1234AB")
        self.assertEqual(order.shipping_country, "NL")

        # Shipping line auto-added
        all_lines = list(order.lines.select_related("product").all())
        shipping_lines = [ol for ol in all_lines if ol.product and ol.product.is_shipping_fee]
        self.assertEqual(len(shipping_lines), 1)
        self.assertEqual(shipping_lines[0].quantity, 1)

        # Total includes shipping
        expected_total = sum(
            (ol.total_price or Decimal("0")) + (ol.total_tax or Decimal("0")) for ol in all_lines
        )
        self.assertEqual(order.total, expected_total)
        self.assertEqual(len(all_lines), 2)  # product + shipping


class TestMollieOrderHappyPath(E2EOrderFlowTestBase):
    """Full Mollie payment flow: create -> pay -> webhook -> processing."""

    def test_mollie_order_happy_path(self) -> None:
        """Mollie order transitions pending->processing after paid webhook, with audit log."""
        # 1. Create order (pending because Mollie)
        order, token = self._create_mollie_order()
        self.assertEqual(order.status, "pending")

        # 2. Create payment via PaymentService
        service = self._create_payment_service_with_mock()
        mollie_id = "tr_e2e_happy"
        self._mock_mollie_create(service, mollie_id=mollie_id)

        payment, checkout_url = service.create_payment(
            order=order,
            redirect_url="https://example.com/return",
            webhook_url="https://example.com/webhook",
        )

        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.mollie_payment_id, mollie_id)
        self.assertIn("mollie.com", checkout_url)

        # 3. Simulate webhook: Mollie says "paid"
        self._mock_mollie_get(service, status="paid", mollie_id=mollie_id)
        updated_payment = service.process_webhook(mollie_id)

        # 4. Verify payment
        self.assertEqual(updated_payment.status, "paid")
        self.assertIsNotNone(updated_payment.paid_at)

        # 5. Verify order transitioned to processing
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

        # 6. Verify OrderStatusLog has pending -> processing
        transition_log = OrderStatusLog.objects.filter(
            order=order, old_status="pending", new_status="processing"
        )
        self.assertEqual(transition_log.count(), 1)


class TestMolliePaymentFailed(E2EOrderFlowTestBase):
    """Mollie payment fails: payment status updates, order stays pending."""

    def test_mollie_payment_failed(self) -> None:
        """Failed Mollie payment updates payment status; order stays pending."""
        order, _ = self._create_mollie_order()
        self.assertEqual(order.status, "pending")

        service = self._create_payment_service_with_mock()
        mollie_id = "tr_e2e_fail"
        self._mock_mollie_create(service, mollie_id=mollie_id)

        payment, _ = service.create_payment(
            order=order,
            redirect_url="https://example.com/return",
            webhook_url="https://example.com/webhook",
        )

        # Webhook: Mollie says "failed"
        self._mock_mollie_get(service, status="failed", mollie_id=mollie_id)
        updated_payment = service.process_webhook(mollie_id)

        self.assertEqual(updated_payment.status, "failed")

        # Order transitions to failed
        order.refresh_from_db()
        self.assertEqual(order.status, "failed")


class TestMolliePaymentExpired(E2EOrderFlowTestBase):
    """Mollie payment expires: payment status updates, order transitions to failed."""

    def test_mollie_payment_expired(self) -> None:
        """Expired Mollie payment updates payment status; order transitions to failed."""
        order, _ = self._create_mollie_order()

        service = self._create_payment_service_with_mock()
        mollie_id = "tr_e2e_expired"
        self._mock_mollie_create(service, mollie_id=mollie_id)

        payment, _ = service.create_payment(
            order=order,
            redirect_url="https://example.com/return",
            webhook_url="https://example.com/webhook",
        )

        # Webhook: Mollie says "expired"
        self._mock_mollie_get(service, status="expired", mollie_id=mollie_id)
        updated_payment = service.process_webhook(mollie_id)

        self.assertEqual(updated_payment.status, "expired")

        # Order transitions to failed
        order.refresh_from_db()
        self.assertEqual(order.status, "failed")


class TestMollieWebhookDuplicateIgnored(E2EOrderFlowTestBase):
    """Idempotency: same webhook fired twice has no duplicate side-effects."""

    def test_mollie_webhook_duplicate_ignored(self) -> None:
        """Second webhook for same payment is ignored: no status change, no duplicate logs."""
        order, _ = self._create_mollie_order()

        service = self._create_payment_service_with_mock()
        mollie_id = "tr_e2e_dup"
        self._mock_mollie_create(service, mollie_id=mollie_id)

        payment, _ = service.create_payment(
            order=order,
            redirect_url="https://example.com/return",
            webhook_url="https://example.com/webhook",
        )

        # First webhook: paid
        self._mock_mollie_get(service, status="paid", mollie_id=mollie_id)
        service.process_webhook(mollie_id)

        # Count logs after first webhook
        log_count_after_first = OrderStatusLog.objects.filter(order=order).count()

        # Second webhook: same payment, same status
        service.process_webhook(mollie_id)

        # Payment still paid
        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")

        # No additional OrderStatusLog entries
        log_count_after_second = OrderStatusLog.objects.filter(order=order).count()
        self.assertEqual(log_count_after_first, log_count_after_second)


@override_settings(BAKERY_NOTIFICATION_EMAIL="bakker@test.nl")
class TestOrderConfirmationEmailSentAfterPayment(E2EOrderFlowTestBase):
    """Email sent automatically when order transitions to 'processing'."""

    @patch("orders.services._order_status_email.enqueue")
    @patch("orders.services._order_confirmation_email.enqueue")
    def test_order_confirmation_email_sent_after_payment(
        self, mock_confirm_enqueue: MagicMock, mock_baker_enqueue: MagicMock
    ) -> None:
        """Paid Mollie webhook enqueuet de orderbevestiging EN de bakker-melding.

        Beide lopen sinds C7 via de email-queue (garantie + dead-letter); we
        asserteren op de enqueue-calls, niet op mail.outbox (zoals
        ready_for_pickup - test-settings draaien Celery niet eager). De
        gerenderde inhoud dekt de renderer-tests.
        """
        order, _ = self._create_mollie_order()

        service = self._create_payment_service_with_mock()
        mollie_id = "tr_e2e_email"
        self._mock_mollie_create(service, mollie_id=mollie_id)

        payment, _ = service.create_payment(
            order=order,
            redirect_url="https://example.com/return",
            webhook_url="https://example.com/webhook",
        )

        # Webhook: paid -> transition -> bevestiging + bakker-melding enqueued
        self._mock_mollie_get(service, status="paid", mollie_id=mollie_id)
        with self.captureOnCommitCallbacks(execute=True):
            service.process_webhook(mollie_id)

        # Klant-bevestiging via de queue
        mock_confirm_enqueue.assert_called_once()
        confirm_kwargs = mock_confirm_enqueue.call_args.kwargs
        self.assertEqual(confirm_kwargs["mail_type"], "order_confirmation")
        self.assertEqual(confirm_kwargs["recipient"], self.customer.email)
        self.assertEqual(confirm_kwargs["context_ids"], {"order_id": order.id})

        # Bakker-melding nu ook via de queue
        mock_baker_enqueue.assert_called_once()
        self.assertEqual(mock_baker_enqueue.call_args.kwargs["mail_type"], "bakery_new_order")


@override_settings(BAKERY_NOTIFICATION_EMAIL="bakker@test.nl")
class TestPaymentFailedEmail(E2EOrderFlowTestBase):
    """Payment failed webhook: order naar failed + payment_failed-email naar klant."""

    @patch("orders.services._order_status_email.enqueue")
    def test_payment_failed_email_sent(self, mock_enqueue: MagicMock) -> None:
        """Failed Mollie webhook -> order failed + payment_failed-mail enqueued (queue sinds C7b)."""
        order, _ = self._create_mollie_order()

        service = self._create_payment_service_with_mock()
        mollie_id = "tr_e2e_fail_email"
        self._mock_mollie_create(service, mollie_id=mollie_id)

        payment, _ = service.create_payment(
            order=order,
            redirect_url="https://example.com/return",
            webhook_url="https://example.com/webhook",
        )

        # Webhook: failed -> transition naar failed-status, payment_failed-mail enqueued
        self._mock_mollie_get(service, status="failed", mollie_id=mollie_id)
        with self.captureOnCommitCallbacks(execute=True):
            service.process_webhook(mollie_id)

        order.refresh_from_db()
        self.assertEqual(order.status, "failed")
        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "payment_failed")
        self.assertEqual(kwargs["recipient"], self.customer.email)
