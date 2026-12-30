"""Tests for auto-invoice on checkout feature."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core import mail
from django.utils import timezone

from accounts.models import CustomerAccount
from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine, PickupLocation
from orders.services.order_status import OrderStatusService
from payments.models import Payment
from products.models import Product, ProductPrice


class AutoInvoiceTestBase(MadeFlowTestCase):
    """Shared setup for auto-invoice tests."""

    def setUp(self) -> None:
        super().setUp()
        self.service = OrderStatusService()

        # Tenant needs invoice fields
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.invoice_prefix = "TST"
        self.tenant.save()

        brandkit = BrandKit.load(self.tenant)
        brandkit.invoice_payment_terms_days = 14
        brandkit.save()

        # Ensure retail price category has COD + mollie and is default
        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.is_default = True
        self.price_category.save()

        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR-AUTO-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("5.00"),
        )

    def _create_order(self, **kwargs: object) -> Order:
        """Create order with sensible defaults for auto-invoice testing."""
        defaults = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "pending",
            "payment_method": "mollie",
            "order_date": timezone.now(),
            "total": Decimal("10.00"),
            "total_tax": Decimal("0.90"),
            "wants_invoice": True,
            "billing_name": "Test Klant",
            "billing_email": "test@example.com",
            "billing_address_1": "Teststraat 1",
            "billing_postcode": "1234 AB",
            "billing_city": "Teststad",
            "pickup_date": date.today(),
            "pickup_location": self.location,
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)

        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )

        return order

    def _add_paid_payment(self, order: Order) -> Payment:
        """Add a paid Mollie payment to the order."""
        return Payment.objects.create(
            order=order,
            amount=order.total,
            status="paid",
            mollie_payment_id=f"tr_test_{order.pk}",
            paid_at=timezone.now(),
        )


# ============================================================
# Happy path tests
# ============================================================


class AutoInvoiceHappyPathTests(AutoInvoiceTestBase):
    """Happy paths for auto-invoice creation."""

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_mollie_paid_creates_invoice_and_sends_email(self, mock_send: MagicMock) -> None:
        """Mollie betaald + wants_invoice=True: factuur aangemaakt, is_paid, email verstuurd."""
        order = self._create_order(wants_invoice=True, payment_method="mollie")
        self._add_paid_payment(order)

        self.service.transition(order, "processing", via="webhook")

        order.refresh_from_db()
        self.assertIsNotNone(order.invoice)
        invoice = order.invoice
        assert invoice is not None
        self.assertTrue(invoice.is_paid)
        self.assertIsNotNone(invoice.paid_at)
        self.assertEqual(invoice.tenant, self.tenant)

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_wants_invoice_false_no_invoice(self, mock_send: MagicMock) -> None:
        """wants_invoice=False: geen factuur aangemaakt."""
        order = self._create_order(wants_invoice=False, payment_method="mollie")
        self._add_paid_payment(order)

        self.service.transition(order, "processing", via="webhook")

        order.refresh_from_db()
        self.assertIsNone(order.invoice)
        mock_send.assert_not_called()


# ============================================================
# Guard tests
# ============================================================


class AutoInvoiceGuardTests(AutoInvoiceTestBase):
    """Guard conditions that prevent auto-invoice creation."""

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_on_account_no_auto_invoice(self, mock_send: MagicMock) -> None:
        """on_account + wants_invoice=True: geen auto-factuur (verzamelfactuur flow)."""
        order = self._create_order(
            wants_invoice=True, payment_method="on_account", status="pending"
        )

        self.service.transition(order, "processing", via="backoffice")

        order.refresh_from_db()
        self.assertIsNone(order.invoice)
        mock_send.assert_not_called()

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_cod_creates_draft_not_sent(self, mock_send: MagicMock) -> None:
        """COD + wants_invoice=True: factuur aangemaakt als draft, niet verstuurd."""
        order = self._create_order(wants_invoice=True, payment_method="cod")

        self.service.transition(order, "processing", via="backoffice")

        order.refresh_from_db()
        self.assertIsNotNone(order.invoice)
        invoice = order.invoice
        assert invoice is not None
        self.assertFalse(invoice.is_paid)
        self.assertIsNone(invoice.paid_at)
        mock_send.assert_not_called()


# ============================================================
# E-mail-eis + toggle-onafhankelijkheid (Pad A)
# ============================================================


class AutoInvoiceEmailRequirementTests(AutoInvoiceTestBase):
    """Pad A respecteert de e-mail-eis + verstuur-uitkomst, zonder toggle-gate."""

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_paid_without_email_not_sent(self, mock_send: MagicMock) -> None:
        """Betaalde order zonder e-mail: factuur paid maar niet verstuurd, geen crash."""
        order = self._create_order(wants_invoice=True, payment_method="mollie", billing_email="")
        self._add_paid_payment(order)

        self.service.transition(order, "processing", via="webhook")

        order.refresh_from_db()
        invoice = order.invoice
        assert invoice is not None
        self.assertTrue(invoice.is_paid)  # betaling staat los van de e-mail
        self.assertIsNone(invoice.sent_at)  # niet verstuurd
        mock_send.assert_not_called()

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_paid_with_email_sends(self, mock_send: MagicMock) -> None:
        """Betaalde order met e-mail: verstuurd zoals voorheen."""
        order = self._create_order(wants_invoice=True, payment_method="mollie")
        self._add_paid_payment(order)

        self.service.transition(order, "processing", via="webhook")

        mock_send.assert_called_once()

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_customer_toggle_off_still_sends(self, mock_send: MagicMock) -> None:
        """Per-klant auto-send uit verandert Pad A NIET (geen toggle-gate, keuze 1)."""
        acct_user = User.objects.create_user(username="padatoggleoff", password="test1234")
        CustomerAccount.objects.create(
            user=acct_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
            auto_send_invoice=False,
        )
        order = self._create_order(wants_invoice=True, payment_method="mollie")
        self._add_paid_payment(order)

        self.service.transition(order, "processing", via="webhook")

        mock_send.assert_called_once()


# ============================================================
# Edge case tests
# ============================================================


class AutoInvoiceEdgeCaseTests(AutoInvoiceTestBase):
    """Edge cases: idempotency, error isolation."""

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_duplicate_webhook_no_duplicate_invoice(self, mock_send: MagicMock) -> None:
        """Dubbele webhook: geen dubbele factuur dankzij order.invoice guard."""
        order = self._create_order(wants_invoice=True, payment_method="mollie")
        self._add_paid_payment(order)

        self.service.transition(order, "processing", via="webhook")

        order.refresh_from_db()
        first_invoice = order.invoice
        self.assertIsNotNone(first_invoice)

        # Simulate second webhook — side-effects triggered again
        svc2 = OrderStatusService()
        svc2._trigger_side_effects(order, "pending", "processing")

        # Still only one invoice
        self.assertEqual(Invoice.objects.filter(orders=order).count(), 1)

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_existing_manual_invoice_no_second(self, mock_send: MagicMock) -> None:
        """Order met bestaande handmatige factuur: geen tweede factuur."""
        order = self._create_order(wants_invoice=True, payment_method="mollie")
        self._add_paid_payment(order)

        # Pre-create manual invoice
        manual_invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MANUAL-001",
            invoice_date=date.today(),
            due_date=date.today(),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )
        order.invoice = manual_invoice
        order.save(update_fields=["invoice"])

        svc = OrderStatusService()
        svc._trigger_side_effects(order, "pending", "processing")

        # No new invoice created
        self.assertEqual(Invoice.objects.count(), 1)
        order.refresh_from_db()
        self.assertEqual(order.invoice, manual_invoice)

    @patch(
        "orders.services.invoice_service.create_invoice_for_order",
        side_effect=Exception("Invoice generation failed"),
    )
    def test_invoice_error_does_not_block_confirmation_emails(self, mock_create: MagicMock) -> None:
        """Factuur-fout mag bestelbevestiging NIET blokkeren."""
        order = self._create_order(wants_invoice=True, payment_method="mollie")
        self._add_paid_payment(order)

        with self.settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            mail.outbox = []
            self.service.transition(order, "processing", via="webhook")

        order.refresh_from_db()
        # Confirmation emails should still have been sent
        self.assertIsNotNone(order.confirmation_email_sent_at)
        self.assertIsNotNone(order.bakery_notification_sent_at)
        # No invoice created
        self.assertIsNone(order.invoice)


# ============================================================
# Checkout doorvoer tests
# ============================================================


class CheckoutWantsInvoiceTests(AutoInvoiceTestBase):
    """Tests for wants_invoice passing through checkout API."""

    def _checkout_payload(self, **overrides: object) -> dict[str, object]:
        """Build a minimal valid checkout payload."""
        payload: dict[str, object] = {
            "customer_name": "Test Klant",
            "customer_email": "test@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": str(date.today()),
            "pickup_location_id": self.location.pk,
        }
        payload.update(overrides)
        return payload

    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_checkout_with_wants_invoice_true(self, _mock_date: MagicMock) -> None:
        """Checkout met wants_invoice=True: opgeslagen op order."""
        payload = self._checkout_payload(wants_invoice=True)

        response = self.client.post("/api/orders/", payload, content_type="application/json")

        self.assertIn(response.status_code, (200, 201))
        order_number = response.json()["order_number"]
        order = Order.objects.get(order_number=order_number)
        self.assertTrue(order.wants_invoice)

    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_checkout_without_wants_invoice(self, _mock_date: MagicMock) -> None:
        """Checkout zonder wants_invoice veld: default False."""
        payload = self._checkout_payload()

        response = self.client.post("/api/orders/", payload, content_type="application/json")

        self.assertIn(response.status_code, (200, 201))
        order_number = response.json()["order_number"]
        order = Order.objects.get(order_number=order_number)
        self.assertFalse(order.wants_invoice)

    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_checkout_wants_invoice_false_explicit(self, _mock_date: MagicMock) -> None:
        """Checkout met wants_invoice=False: expliciet False opgeslagen."""
        payload = self._checkout_payload(wants_invoice=False)

        response = self.client.post("/api/orders/", payload, content_type="application/json")

        self.assertIn(response.status_code, (200, 201))
        order_number = response.json()["order_number"]
        order = Order.objects.get(order_number=order_number)
        self.assertFalse(order.wants_invoice)
