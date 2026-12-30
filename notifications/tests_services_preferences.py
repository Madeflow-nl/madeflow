"""Tests voor de voorkeuren-guard + verstuur-wrappers (notifications.services.preferences).

De guard is ADR-0002 laag 2: ook callers die de command-queryset-filter of een
serializer overslaan (resend, shell) worden fail-closed geweigerd voor een
afgemelde klant. De command-tests bewijzen laag 1 (queryset-filter).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from notifications.models import EmailDeliveryLog
from notifications.services.preferences import (
    customer_wants,
    send_baking_reminder,
    send_review_google,
    send_review_rating,
)
from notifications.services.resend import resend_order_email
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class CustomerWantsGuardTests(MadeFlowTestCase):
    def test_baking_reminder_default_true(self) -> None:
        self.assertTrue(customer_wants("baking_reminder", self.customer))

    def test_baking_reminder_false_when_disabled(self) -> None:
        self.customer.baking_reminder_enabled = False
        self.assertFalse(customer_wants("baking_reminder", self.customer))

    def test_review_types_default_true(self) -> None:
        self.assertTrue(customer_wants("review_google", self.customer))
        self.assertTrue(customer_wants("review_rating", self.customer))

    def test_review_types_false_when_disabled(self) -> None:
        self.customer.review_request_enabled = False
        self.assertFalse(customer_wants("review_google", self.customer))
        self.assertFalse(customer_wants("review_rating", self.customer))

    def test_unknown_type_is_transactional_true(self) -> None:
        """Onbekend type = transactionele mail, altijd door."""
        self.assertTrue(customer_wants("order_confirmation", self.customer))


class _OrderFixtureBase(MadeFlowTestCase):
    """Levert verzendbare order-fixtures bovenop MadeFlowTestCase."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "info@testbakkerij.nl"
        self.tenant.company_phone = "+31612345678"
        self.tenant.save(update_fields=["notification_email", "company_phone"])
        BrandKit.load(self.tenant)
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Croissant", sku="CROI-PREF", is_active=True
        )

    def _make_order(self, *, pickup_date: Any, status: str = "processing", **kwargs: Any) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date=pickup_date,
            status=status,
            order_date=timezone.now(),
            total=Decimal("7.50"),
            fulfilment_type="pickup",
            **kwargs,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )
        return order


class SendWrapperGuardTests(_OrderFixtureBase):
    """De wrappers weigeren fail-closed bij een afgemelde klant (buitendeur overgeslagen)."""

    def setUp(self) -> None:
        super().setUp()
        self.order = self._make_order(pickup_date=timezone.now().date() + timedelta(days=1))

    def test_baking_reminder_blocked_when_disabled(self) -> None:
        self.customer.baking_reminder_enabled = False
        self.customer.save(update_fields=["baking_reminder_enabled"])
        self.assertFalse(send_baking_reminder(self.order))
        self.assertEqual(len(mail.outbox), 0)

    def test_review_google_blocked_when_disabled(self) -> None:
        self.customer.review_request_enabled = False
        self.customer.save(update_fields=["review_request_enabled"])
        self.assertFalse(send_review_google(self.order))
        self.assertEqual(len(mail.outbox), 0)

    def test_review_rating_blocked_when_disabled(self) -> None:
        self.customer.review_request_enabled = False
        self.customer.save(update_fields=["review_request_enabled"])
        self.assertFalse(send_review_rating(self.order))
        self.assertEqual(len(mail.outbox), 0)

    def test_delegates_to_send_when_enabled(self) -> None:
        """Toggle aan (default) -> guard laat door en delegeert aan _send_customer_email."""
        with patch(
            "notifications.services.preferences._send_customer_email", return_value=True
        ) as mocked:
            self.assertTrue(send_baking_reminder(self.order))
        mocked.assert_called_once()


class BakingReminderCommandTests(FrozenTimeMixin, _OrderFixtureBase):
    def test_command_sends_for_opted_in_customer(self) -> None:
        tomorrow = (timezone.now() + timedelta(days=1)).date()
        order = self._make_order(pickup_date=tomorrow)
        call_command("send_baking_reminders", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        order.refresh_from_db()
        self.assertIsNotNone(order.baking_reminder_sent_at)

    def test_command_skips_opted_out_customer(self) -> None:
        self.customer.baking_reminder_enabled = False
        self.customer.save(update_fields=["baking_reminder_enabled"])
        tomorrow = (timezone.now() + timedelta(days=1)).date()
        order = self._make_order(pickup_date=tomorrow)
        call_command("send_baking_reminders", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 0)
        order.refresh_from_db()
        self.assertIsNone(order.baking_reminder_sent_at)


class ReviewRequestCommandTests(FrozenTimeMixin, _OrderFixtureBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.google_place_id = "test-place-id"
        self.tenant.save(update_fields=["google_place_id"])

    def test_command_sends_for_opted_in_customer(self) -> None:
        long_ago = (timezone.now() - timedelta(days=3)).date()
        order = self._make_order(pickup_date=long_ago, status="completed")
        call_command("send_review_requests", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        order.refresh_from_db()
        self.assertIsNotNone(order.review_request_sent_at)

    def test_command_skips_opted_out_customer(self) -> None:
        self.customer.review_request_enabled = False
        self.customer.save(update_fields=["review_request_enabled"])
        long_ago = (timezone.now() - timedelta(days=3)).date()
        order = self._make_order(pickup_date=long_ago, status="completed")
        call_command("send_review_requests", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 0)
        order.refresh_from_db()
        self.assertIsNone(order.review_request_sent_at)


class ResendGuardTests(_OrderFixtureBase):
    """Resend van een afmeldbare mail loopt door de guard (resend.py resolved preferences)."""

    def setUp(self) -> None:
        super().setUp()
        self.order = self._make_order(pickup_date=timezone.now().date())
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            order_id=self.order.id,
            email_type="review_rating",
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="test@example.com",
            sender_domain="mg.example.com",
            mailgun_event_id="evt-pref-resend-1",
        )

    def test_resend_review_rating_blocked_for_opted_out_customer(self) -> None:
        self.customer.review_request_enabled = False
        self.customer.save(update_fields=["review_request_enabled"])
        self.assertFalse(resend_order_email(self.order, "review_rating"))
        self.assertEqual(len(mail.outbox), 0)
