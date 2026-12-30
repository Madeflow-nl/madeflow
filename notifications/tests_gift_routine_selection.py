"""Spec 35: routineselectie en enqueue slaan een cadeauorder over.

De bakherinnering (cron), "klaar om op te halen" (statusovergang) en het
reviewverzoek (cron) gaan niet naar een cadeauorder. Een andere order van
dezelfde klant en orders van een andere tenant houden hun mail. Alle mail is
lokale capture.
"""

from __future__ import annotations

from datetime import date, timedelta
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from branding.models import BrandKit
from gifts.tests_services_order_mail_context import GiftOrderMailBase
from notifications.management.commands.send_baking_reminders import Command as BakingCommand
from notifications.management.commands.send_review_requests import Command as ReviewCommand
from orders.models import Order
from orders.services._ready_for_pickup_email import enqueue_ready_for_pickup
from orders.services.order_status import OrderStatusService


class GiftRoutineSelectionBase(GiftOrderMailBase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.customer.email = "sam@example.com"
        self.customer.save(update_fields=["email"])
        self.other_customer.email = "ander@example.com"
        self.other_customer.save(update_fields=["email"])

    def plain_order(self, *, status: str, pickup_date: date, tenant_side: str = "own") -> Order:
        own = tenant_side == "own"
        return Order.objects.create(
            tenant=self.tenant if own else self.other_tenant,
            customer=self.customer if own else self.other_customer,
            status=status,
            order_date=timezone.now(),
            pickup_date=pickup_date,
            total=self.order.total,
        )


class GiftBakingReminderSelectionTests(GiftRoutineSelectionBase):
    def setUp(self) -> None:
        super().setUp()
        self.tomorrow = (timezone.now() + timedelta(days=1)).date()
        Order.objects.filter(pk=self.order.pk).update(
            status="processing", pickup_date=self.tomorrow
        )
        self.plain = self.plain_order(status="processing", pickup_date=self.tomorrow)
        self.foreign = self.plain_order(
            status="processing", pickup_date=self.tomorrow, tenant_side="other"
        )

    def test_selection_leaves_out_only_the_gift_order_in_one_query(self) -> None:
        with self.assertNumQueries(1):
            eligible = list(BakingCommand()._get_eligible_orders(self.tomorrow, self.tenant))
        self.assertEqual(eligible, [self.plain])
        foreign = list(BakingCommand()._get_eligible_orders(self.tomorrow, self.other_tenant))
        self.assertEqual(foreign, [self.foreign])

    def test_cron_mails_the_plain_orders_but_not_the_gift_order(self) -> None:
        call_command("send_baking_reminders", stdout=StringIO())
        self.assertCountEqual(
            [m.to[0] for m in mail.outbox], ["sam@example.com", "ander@example.com"]
        )
        self.assertIsNone(Order.objects.get(pk=self.order.pk).baking_reminder_sent_at)
        self.plain.refresh_from_db()
        self.assertIsNotNone(self.plain.baking_reminder_sent_at)


class GiftReviewSelectionTests(GiftRoutineSelectionBase):
    def test_review_selection_is_per_tenant_and_skips_only_the_gift_order(self) -> None:
        picked_up = timezone.localdate() - timedelta(days=3)
        Order.objects.filter(pk=self.order.pk).update(status="completed", pickup_date=picked_up)
        plain = self.plain_order(status="completed", pickup_date=picked_up)
        foreign = self.plain_order(status="completed", pickup_date=picked_up, tenant_side="other")
        own = list(ReviewCommand()._get_eligible_orders(timezone.localdate(), self.tenant))
        other = list(ReviewCommand()._get_eligible_orders(timezone.localdate(), self.other_tenant))
        self.assertEqual((own, other), ([plain], [foreign]))


@patch("orders.services._ready_for_pickup_email.enqueue")
class GiftReadyForPickupEnqueueTests(GiftRoutineSelectionBase):
    def to_ready(self, order: Order) -> None:
        Order.objects.filter(pk=order.pk).update(status="processing")
        fresh = Order.objects.select_related("tenant", "customer").get(pk=order.pk)
        with self.captureOnCommitCallbacks(execute=True):
            OrderStatusService().transition(fresh, "ready_pickup")

    # Besluit 26 sep 2026: ook een cadeauklant hoort dat het broodje klaarligt.
    def test_status_change_of_gift_order_enqueues_ready_mail(self, enqueue: MagicMock) -> None:
        self.to_ready(self.order)
        self.assertEqual(Order.objects.get(pk=self.order.pk).status, "ready_pickup")
        self.assertEqual(enqueue.call_args.kwargs["mail_type"], "ready_for_pickup")
        self.assertEqual(enqueue.call_args.kwargs["context_ids"], {"order_id": self.order.pk})

    def test_plain_order_of_same_customer_still_gets_it(self, enqueue: MagicMock) -> None:
        plain = self.plain_order(status="processing", pickup_date=timezone.localdate())
        self.to_ready(plain)
        self.assertEqual(enqueue.call_args.kwargs["mail_type"], "ready_for_pickup")
        self.assertEqual(enqueue.call_args.kwargs["context_ids"], {"order_id": plain.pk})

    @patch("gifts.services.mail_policy.GIFT_SUPPRESSED_MAIL_TYPES", frozenset({"ready_for_pickup"}))
    def test_direct_enqueue_cannot_pass_the_policy(self, enqueue: MagicMock) -> None:
        # Vangnet blijft bewaakt voor elk type in de beleidslijst.
        gift_order = Order.objects.select_related("customer").get(pk=self.order.pk)
        with self.captureOnCommitCallbacks(execute=True):
            enqueue_ready_for_pickup(gift_order)
            enqueue_ready_for_pickup(gift_order)
        self.assertEqual(enqueue.call_count, 0)
