"""Tests for order cancelled email template and side-effect."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from notifications.context import build_order_cancelled_context
from notifications.services import send_order_cancelled
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_status import OrderStatusService
from products.models import Product


class OrderCancelledTestCase(TestCase):
    """Base test case with common setup."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.name = "Test Bakkerij"
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.company_phone = "+31612345678"
        self.tenant.notification_email = "info@testbakkerij.nl"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.save()

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Jansen",
            email="jan@example.com",
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
            is_active=True,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CROI-001",
            is_active=True,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("7.50"),
            fulfilment_type="pickup",
            payment_method="mollie",
        )
        self.order_line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )

    def _render(self, **overrides: object) -> str:
        """Render order cancelled template."""
        if overrides:
            for key, value in overrides.items():
                setattr(self.order, key, value)
            self.order.save()
        context = build_order_cancelled_context(self.order)
        return render_to_string("emails/order_cancelled.html", context)


class VoucherRestoreMailTests(OrderCancelledTestCase):
    """Een bondeel dat terug op de cadeaubon staat, is geen Mollie-terugstorting."""

    def _refund(self, amount: str, method: str | None, mollie_id: str) -> None:
        from core.constants import GIFT_VOUCHER_METHOD
        from payments.models import Payment, Refund

        payment = Payment.objects.create(
            order=self.order,
            amount=Decimal(amount),
            status="paid",
            mollie_payment_id=mollie_id,
            paid_at=timezone.now(),
        )
        Refund.objects.create(
            payment=payment,
            mollie_refund_id=None if method else f"re_{mollie_id}",
            amount=Decimal(amount),
            status=Refund.STATUS_REFUNDED if method else Refund.STATUS_PENDING,
            metadata={"method": GIFT_VOUCHER_METHOD} if method else {},
        )

    def test_alleen_bondeel_belooft_geen_mollie(self) -> None:
        self._refund("7.50", "bon", "tr_bon_alleen")
        context = build_order_cancelled_context(self.order)
        self.assertFalse(context["refund_info"])
        self.assertEqual(context["refund_amount"], "")
        html = render_to_string("emails/order_cancelled.html", context)
        self.assertNotIn("Mollie", html)
        self.assertIn("staat weer op die bon", html)
        self.assertIn("7,50", html)

    def test_gemengd_noemt_alleen_het_geld_bij_mollie(self) -> None:
        self._refund("5.00", None, "tr_geld_deel")
        self._refund("2.50", "bon", "tr_bon_deel")
        context = build_order_cancelled_context(self.order)
        self.assertTrue(context["refund_info"])
        self.assertEqual(context["refund_amount"], "5,00")
        self.assertEqual(context["voucher_restored_amount"], "2,50")
        html = render_to_string("emails/order_cancelled.html", context)
        self.assertIn("Mollie", html)
        self.assertIn("staat weer op die bon", html)

    def test_zonder_bon_geen_bonzin(self) -> None:
        self._refund("7.50", None, "tr_geen_bon")
        html = render_to_string(
            "emails/order_cancelled.html", build_order_cancelled_context(self.order)
        )
        self.assertNotIn("staat weer op die bon", html)


# ---------------------------------------------------------------------------
# Template rendering tests
# ---------------------------------------------------------------------------


class TemplateRenderingTests(OrderCancelledTestCase):
    """Tests for order cancelled template rendering."""

    def test_renders_without_errors(self) -> None:
        """Template renders without errors."""
        html = self._render()
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 0)

    def test_status_banner_danger_color(self) -> None:
        """Status banner shows 'Bestelling geannuleerd' in red."""
        html = self._render()
        self.assertIn("Bestelling geannuleerd", html)
        context = build_order_cancelled_context(self.order)
        self.assertIn(context["danger"], html)
        self.assertIn(context["danger_tint"], html)

    def test_with_cancellation_reason(self) -> None:
        """Cancellation reason is shown when present."""
        html = self._render(cancellation_reason="Product niet meer beschikbaar")
        self.assertIn("Product niet meer beschikbaar", html)
        self.assertIn("Reden:", html)

    def test_without_cancellation_reason(self) -> None:
        """Cancellation reason block is hidden when empty."""
        html = self._render(cancellation_reason="")
        self.assertNotIn("Reden:", html)

    def test_with_refund_info_when_refunded_at_set(self) -> None:
        """refund_info copy: getoond bij gezette order.refunded_at (legacy fallback)."""
        html = self._render(payment_method="mollie", refunded_at=timezone.now())
        self.assertIn("teruggestort", html)

    def test_with_refund_info_when_active_refund_record_exists(self) -> None:
        """refund_info ook getoond bij actieve Refund-record (queued/pending).

        Dit is het scenario direct na cancel-met-refund: Refund.status=pending,
        order.refunded_at nog None (wacht op webhook). Klant moet wel meteen
        weten dat het geld eraan komt.
        """
        from decimal import Decimal

        from payments.models import Payment, Refund

        payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("7.50"),
            status="paid",
            mollie_payment_id="tr_active_refund_test",
            paid_at=timezone.now(),
        )
        Refund.objects.create(
            payment=payment,
            mollie_refund_id="re_pending_test",
            amount=Decimal("7.50"),
            status=Refund.STATUS_PENDING,
        )
        html = self._render(payment_method="mollie", refunded_at=None)
        self.assertIn("teruggestort", html)
        # Bedrag in copy (NL-notatie via _format_price: komma als decimal)
        self.assertIn("7,50", html)

    def test_no_refund_info_when_only_failed_refund(self) -> None:
        """Refund.status=failed mag NIET de 'geld komt terug'-copy triggeren.

        Klant zou met failed-refund geen geld krijgen; valse verwachting voorkomen.
        """
        from decimal import Decimal

        from payments.models import Payment, Refund

        payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("5.00"),
            status="paid",
            mollie_payment_id="tr_failed_refund_test",
            paid_at=timezone.now(),
        )
        Refund.objects.create(
            payment=payment,
            amount=Decimal("5.00"),
            status=Refund.STATUS_FAILED,
        )
        html = self._render(payment_method="mollie", refunded_at=None)
        self.assertNotIn("teruggestort", html)

    def test_without_refund_info_when_mollie_but_not_refunded(self) -> None:
        """Mollie-order ZONDER Refund-record en zonder refunded_at: geen copy.

        Voor de fix gebruikte de context payment_method == 'mollie' als trigger,
        waardoor elke geannuleerde Mollie-order suggereerde dat het geld terug
        kwam, ook als de bakker bewust geen refund had gedaan.
        """
        html = self._render(payment_method="mollie", refunded_at=None)
        self.assertNotIn("teruggestort", html)

    def test_without_refund_info_cod(self) -> None:
        """COD-order toont geen refund-copy ongeacht refunded_at."""
        html = self._render(payment_method="cod")
        self.assertNotIn("teruggestort", html)

    def test_products_strikethrough(self) -> None:
        """Products are shown with strikethrough styling."""
        html = self._render()
        self.assertIn("Croissant", html)
        self.assertIn("line-through", html)

    def test_cta_links_to_webshop(self) -> None:
        """CTA button links to webshop."""
        html = self._render()
        self.assertIn("Naar de webshop", html)
        self.assertIn("testbakkerij.nl", html)


# ---------------------------------------------------------------------------
# Side-effect tests
# ---------------------------------------------------------------------------


class SideEffectTests(OrderCancelledTestCase):
    """Tests for cancelled email side-effect on status transition."""

    @patch("orders.services._order_status_email.enqueue")
    def test_transition_to_cancelled_sends_email(self, mock_enqueue: MagicMock) -> None:
        """Transitie naar cancelled enqueuet de annulering-mail (queue sinds C7b)."""
        service = OrderStatusService()
        with self.captureOnCommitCallbacks(execute=True):
            service.transition(self.order, "cancelled", via="backoffice")
        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "order_cancelled")
        self.assertEqual(kwargs["recipient"], "jan@example.com")

    def test_cancellation_reason_saved_on_order(self) -> None:
        """Cancellation reason is included in email context."""
        self.order.cancellation_reason = "Bakkerij dicht"
        self.order.save(update_fields=["cancellation_reason"])

        context = build_order_cancelled_context(self.order)
        self.assertEqual(context["cancellation_reason"], "Bakkerij dicht")


# ---------------------------------------------------------------------------
# Send function tests
# ---------------------------------------------------------------------------


class SendOrderCancelledTests(OrderCancelledTestCase):
    """Tests for send_order_cancelled service function."""

    def test_sends_email_to_customer(self) -> None:
        """send_order_cancelled sends email to customer."""
        result = send_order_cancelled(self.order)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])

    def test_email_contains_order_number(self) -> None:
        """Sent email HTML body contains order number."""
        send_order_cancelled(self.order)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        assert isinstance(msg, EmailMultiAlternatives)
        html_content = str(msg.alternatives[0][0])
        self.assertIn(self.order.order_number, html_content)

    def test_no_email_without_customer(self) -> None:
        """send_order_cancelled returns False without customer email."""
        self.customer.email = ""
        self.customer.save()
        result = send_order_cancelled(self.order)
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)
