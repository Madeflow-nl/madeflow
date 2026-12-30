"""Tests voor het sweep-command ``process_bounce_retries`` (COMMIT_6).

FrozenTimeMixin bevriest ``timezone.now()`` op wo 2026-05-06 12:00; due/niet-due
wordt bepaald t.o.v. die vaste klok. ``enqueue`` wordt gemockt - geen echte mail.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.management import call_command
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from notifications.models import BounceRetry, EmailDeliveryLog
from orders.models import Order

RECIPIENT = "klant@example.com"
ENQUEUE_PATH = "notifications.management.commands.process_bounce_retries.enqueue"


class ProcessBounceRetriesTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.now = timezone.now()

    def _make_row(
        self,
        *,
        offset_minutes: int,
        attempts: int = 1,
        order_id: int = 42,
        status: str = BounceRetry.Status.SCHEDULED,
    ) -> BounceRetry:
        return BounceRetry.objects.create(
            tenant=self.tenant,
            mail_type="order_confirmation",
            recipient=RECIPIENT,
            context_ids={"order_id": order_id},
            retry_key=f"{self.tenant.pk}:order_confirmation:{order_id}",
            attempts=attempts,
            status=status,
            next_attempt_at=self.now + timedelta(minutes=offset_minutes),
        )

    def test_due_row_is_enqueued_with_per_attempt_key(self) -> None:
        row = self._make_row(offset_minutes=-1, attempts=1)
        with patch(ENQUEUE_PATH) as mock_enqueue:
            call_command("process_bounce_retries")

        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["idempotency_key"], "order_confirmation:42:retry1")
        self.assertEqual(kwargs["mail_type"], "order_confirmation")
        self.assertEqual(kwargs["context_ids"], {"order_id": 42})

        row.refresh_from_db()
        self.assertEqual(row.status, BounceRetry.Status.SCHEDULED)
        self.assertIsNone(row.next_attempt_at)

    def test_not_due_row_is_skipped(self) -> None:
        self._make_row(offset_minutes=60)  # in de toekomst
        with patch(ENQUEUE_PATH) as mock_enqueue:
            call_command("process_bounce_retries")
        mock_enqueue.assert_not_called()

    def test_already_delivered_resolves_without_enqueue(self) -> None:
        row = self._make_row(offset_minutes=-1)
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email=RECIPIENT,
            sender_domain="mg.x.nl",
            email_type="order_confirmation",
            order_id=42,
            mailgun_event_id="deliv-sweep-1",
        )
        with patch(ENQUEUE_PATH) as mock_enqueue:
            call_command("process_bounce_retries")
        mock_enqueue.assert_not_called()
        row.refresh_from_db()
        self.assertEqual(row.status, BounceRetry.Status.RESOLVED)
        self.assertIsNone(row.next_attempt_at)

    def test_terminal_order_resolves_without_enqueue(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            status="cancelled",
            fulfilment_type="pickup",
        )
        row = self._make_row(offset_minutes=-1, order_id=order.pk)
        with patch(ENQUEUE_PATH) as mock_enqueue:
            call_command("process_bounce_retries")
        mock_enqueue.assert_not_called()
        row.refresh_from_db()
        self.assertEqual(row.status, BounceRetry.Status.RESOLVED)

    def test_double_sweep_does_not_double_enqueue(self) -> None:
        self._make_row(offset_minutes=-1)
        with patch(ENQUEUE_PATH) as mock_enqueue:
            call_command("process_bounce_retries")
            call_command("process_bounce_retries")
        # Tweede run vindt de rij niet meer als due (next_attempt_at None).
        mock_enqueue.assert_called_once()

    def test_dry_run_does_not_enqueue_or_mutate(self) -> None:
        row = self._make_row(offset_minutes=-1)
        with patch(ENQUEUE_PATH) as mock_enqueue:
            call_command("process_bounce_retries", "--dry-run")
        mock_enqueue.assert_not_called()
        row.refresh_from_db()
        self.assertEqual(row.status, BounceRetry.Status.SCHEDULED)
        self.assertIsNotNone(row.next_attempt_at)

    def test_resolved_row_is_not_picked_up(self) -> None:
        self._make_row(offset_minutes=-1, status=BounceRetry.Status.RESOLVED)
        with patch(ENQUEUE_PATH) as mock_enqueue:
            call_command("process_bounce_retries")
        mock_enqueue.assert_not_called()
