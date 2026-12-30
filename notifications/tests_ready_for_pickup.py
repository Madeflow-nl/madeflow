"""Tests for ready-for-pickup email template and side-effect."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core import mail
from django.template.loader import render_to_string
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from notifications.context import build_ready_for_pickup_context
from notifications.services import send_ready_for_pickup
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_status import OrderStatusService
from products.models import Product
from shop.models import FaqItem


class ReadyForPickupTestCase(TestCase):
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
            name="Winkel Centrum",
            type="shop",
            is_active=True,
            address="Kerkstraat 1, Amsterdam",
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
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )

    def _render(self) -> str:
        context = build_ready_for_pickup_context(self.order)
        return render_to_string("emails/ready_for_pickup.html", context)


# ---------------------------------------------------------------------------
# Template rendering tests
# ---------------------------------------------------------------------------


class TemplateRenderingTests(ReadyForPickupTestCase):
    """Tests for ready-for-pickup template rendering."""

    def test_renders_without_errors(self) -> None:
        """Template renders without errors."""
        html = self._render()
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 0)

    def test_status_banner_green(self) -> None:
        """Status banner shows green 'Je bestelling ligt voor je klaar!'."""
        html = self._render()
        self.assertIn("Je bestelling ligt voor je klaar!", html)
        context = build_ready_for_pickup_context(self.order)
        self.assertIn(context["success"], html)
        self.assertIn(context["success_tint"], html)

    def test_google_maps_link_present(self) -> None:
        """Google Maps directions link is present and correctly encoded."""
        html = self._render()
        self.assertIn("google.com/maps/dir/", html)
        self.assertIn("Kerkstraat", html)

    def test_opening_hours_visible(self) -> None:
        """Opening hours are shown when available."""
        self.location.opening_hours = "Ma-Za 08:00-17:00"
        self.location.save()
        html = self._render()
        self.assertIn("Openingstijden", html)

    def test_faq_tip_not_shown_in_ready_email(self) -> None:
        """FAQ tip is no longer shown in ready-for-pickup email."""
        FaqItem.objects.filter(tenant=self.tenant).delete()
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Hoe bewaar ik brood?",
            answer="In een katoenen zak op kamertemperatuur.",
            is_active=True,
            sort_order=1,
        )
        html = self._render()
        self.assertNotIn("Hoe bewaar ik brood?", html)
        self.assertNotIn("katoenen zak", html)

    def test_faq_tip_not_shown_when_none(self) -> None:
        """FAQ tip block is hidden when no active FAQ items exist."""
        FaqItem.objects.filter(tenant=self.tenant, is_active=True).delete()
        context = build_ready_for_pickup_context(self.order)
        self.assertIsNone(context["faq_tip"])

    def test_faq_tip_deterministic(self) -> None:
        """Same order always gets the same FAQ tip."""
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Tip 1",
            answer="Antwoord 1",
            is_active=True,
            sort_order=1,
        )
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Tip 2",
            answer="Antwoord 2",
            is_active=True,
            sort_order=2,
        )
        ctx1 = build_ready_for_pickup_context(self.order)
        ctx2 = build_ready_for_pickup_context(self.order)
        self.assertEqual(ctx1["faq_tip"], ctx2["faq_tip"])

    def test_no_product_rows_in_email(self) -> None:
        """Ready-for-pickup email does not contain product rows."""
        html = self._render()
        self.assertNotIn("7.50", html)
        self.assertNotIn("2.50", html)

    def test_cta_route_plannen(self) -> None:
        """CTA button says 'Route plannen'."""
        html = self._render()
        self.assertIn("Route plannen", html)


# ---------------------------------------------------------------------------
# Side-effect tests
# ---------------------------------------------------------------------------


class SideEffectTests(ReadyForPickupTestCase):
    """Tests for ready-for-pickup email side-effect on status transition."""

    @patch("orders.services._ready_for_pickup_email.enqueue")
    def test_processing_to_ready_pickup_sends_email(self, mock_enqueue: MagicMock) -> None:
        """Transitioning processing -> ready_pickup enqueues ready-for-pickup mail.

        Mail loopt sinds 2026-05-09 via de email-queue (Celery + Mailgun) ipv
        direct via Django backend. Test asserteert daarom op enqueue-call,
        niet op mail.outbox.
        """
        service = OrderStatusService()
        with self.captureOnCommitCallbacks(execute=True):
            service.transition(self.order, "ready_pickup", via="backoffice")
        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "ready_for_pickup")
        self.assertEqual(kwargs["recipient"], "jan@example.com")
        self.assertEqual(kwargs["context_ids"], {"order_id": self.order.pk})

    def test_ready_pickup_to_completed_does_not_send_email(self) -> None:
        """Transitioning ready_pickup -> completed does NOT send ready email."""
        self.order.status = "ready_pickup"
        self.order.save(update_fields=["status"])
        service = OrderStatusService()
        service.transition(self.order, "completed", via="backoffice")
        # No ready-for-pickup email should be sent
        for msg in mail.outbox:
            self.assertNotIn("ligt klaar", msg.subject)

    @patch("orders.services._order_status_email.enqueue")
    def test_processing_to_ready_shipping_sends_shipped_email(
        self, mock_enqueue: MagicMock
    ) -> None:
        """processing -> ready_shipping enqueuet de shipped-mail (queue sinds C7b)."""
        self.order.fulfilment_type = "delivery"
        self.order.save(update_fields=["fulfilment_type"])
        service = OrderStatusService()
        with self.captureOnCommitCallbacks(execute=True):
            service.transition(self.order, "ready_shipping", via="backoffice")
        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "order_shipped")
        self.assertEqual(kwargs["recipient"], "jan@example.com")

    @patch("orders.services._ready_for_pickup_email.enqueue")
    def test_ready_pickup_sends_pickup_email_regardless_of_fulfilment_type(
        self, mock_enqueue: MagicMock
    ) -> None:
        """ready_pickup enqueues pickup-mail ook bij delivery fulfilment_type."""
        self.order.fulfilment_type = "delivery"
        self.order.save(update_fields=["fulfilment_type"])
        service = OrderStatusService()
        with self.captureOnCommitCallbacks(execute=True):
            service.transition(self.order, "ready_pickup", via="backoffice")
        mock_enqueue.assert_called_once()
        self.assertEqual(mock_enqueue.call_args.kwargs["mail_type"], "ready_for_pickup")


# ---------------------------------------------------------------------------
# Send function tests
# ---------------------------------------------------------------------------


class SendReadyForPickupTests(ReadyForPickupTestCase):
    """Tests for send_ready_for_pickup service function."""

    def test_sends_email_to_customer(self) -> None:
        """send_ready_for_pickup sends email to customer."""
        result = send_ready_for_pickup(self.order)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])

    def test_no_email_without_customer(self) -> None:
        """send_ready_for_pickup returns False without customer email."""
        self.customer.email = ""
        self.customer.save()
        result = send_ready_for_pickup(self.order)
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)


# ---------------------------------------------------------------------------
# Bulk action tests
# ---------------------------------------------------------------------------


class BulkReadyTests(ReadyForPickupTestCase):
    """Tests for bulk action: multiple orders to ready."""

    @patch("orders.services._ready_for_pickup_email.enqueue")
    def test_bulk_transition_sends_email_per_order(self, mock_enqueue: MagicMock) -> None:
        """Each order in bulk transition enqueues its own ready-for-pickup mail."""
        order2 = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=order2,
            product=self.product,
            quantity=2,
            unit_price=Decimal("2.50"),
            total_price=Decimal("5.00"),
        )
        service = OrderStatusService()
        with self.captureOnCommitCallbacks(execute=True):
            service.transition(self.order, "ready_pickup", via="backoffice")
            service.transition(order2, "ready_pickup", via="backoffice")
        self.assertEqual(mock_enqueue.call_count, 2)
        order_ids = {call.kwargs["context_ids"]["order_id"] for call in mock_enqueue.call_args_list}
        self.assertEqual(order_ids, {self.order.pk, order2.pk})

    def test_invalid_transition_skipped_in_bulk(self) -> None:
        """Invalid transitions (e.g. pending -> ready_pickup) raise error but don't crash."""
        from orders.services.order_status import InvalidTransitionError

        pending_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="pending",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            fulfilment_type="pickup",
        )
        service = OrderStatusService()
        with self.assertRaises(InvalidTransitionError):
            service.transition(pending_order, "ready_pickup", via="backoffice")
        self.assertEqual(len(mail.outbox), 0)
