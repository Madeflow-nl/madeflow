"""Spec 36: de queue-worker toetst het cadeaubeleid vlak vóór verzending.

Een klaar-melding die al in de queue stond (of een retry daarvan) gaat niet
alsnog uit als de order inmiddels een cadeauorder is. De bevestiging en
noodzakelijke mails van een cadeauorder, en de klaar-melding van een gewone
order, gaan gewoon. Een routinemail zonder geldig order_id is fail-closed.
Alle mail is lokale capture.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import fakeredis
from celery.exceptions import Retry
from django.core import mail
from django.utils import timezone

from branding.models import BrandKit
from gifts.models import GiftGrant
from gifts.tests_services_order_mail_context import GiftOrderMailBase
from notifications.email_queue.tasks import send_email_task
from notifications.exceptions import MailPermanent, MailTransient
from orders.models import Order


class GiftRoutineRetryTests(GiftOrderMailBase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.customer.email = "sam@example.com"
        self.customer.save(update_fields=["email"])
        self.enterContext(
            patch("notifications.email_queue.tasks.get_redis", return_value=fakeredis.FakeRedis())
        )
        self.enterContext(
            patch("notifications.email_queue.tasks.acquire_rate_token", return_value=(True, 0.0))
        )
        self.plain = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=self.pickup_date,
            pickup_location=self.location,
            total=self.order.total,
        )

    def send(self, mail_type: str, context_ids: dict[str, Any], key: str = "k") -> None:
        send_email_task(
            tenant_id=self.tenant.pk,
            mail_type=mail_type,
            recipient="sam@example.com",
            context_ids=context_ids,
            idempotency_key=f"{mail_type}:{key}",
        )

    def bind_gift_to_plain_order(self) -> None:
        GiftGrant.objects.filter(pk=self.grant.pk).update(order=self.plain, order_line=None)

    # Besluit 26 sep 2026: een cadeauorder krijgt wel de klaar-mail.
    def test_queued_ready_mail_of_gift_order_is_sent(self) -> None:
        self.send("ready_for_pickup", {"order_id": self.order.pk})
        self.assertEqual(len(mail.outbox), 1)

    def test_retry_of_ready_mail_after_binding_still_sends(self) -> None:
        with (
            patch(
                "notifications.email_queue.tasks._prepare_message",
                side_effect=MailTransient("provider tijdelijk weg"),
            ),
            self.assertRaises((MailTransient, Retry)),
        ):
            self.send("ready_for_pickup", {"order_id": self.plain.pk})
        self.bind_gift_to_plain_order()
        self.send("ready_for_pickup", {"order_id": self.plain.pk})
        self.assertEqual(len(mail.outbox), 1)

    # Het vangnet in de queue blijft bewaakt voor elk type in de beleidslijst;
    # hier tijdelijk met de klaar-mail erin, omdat dat het queued routinetype is.
    @patch("gifts.services.mail_policy.GIFT_SUPPRESSED_MAIL_TYPES", frozenset({"ready_for_pickup"}))
    def test_queue_guard_stops_listed_type_queued_before_binding(self) -> None:
        self.bind_gift_to_plain_order()
        self.send("ready_for_pickup", {"order_id": self.plain.pk})
        self.assertEqual(len(mail.outbox), 0)

    @patch("gifts.services.mail_policy.GIFT_SUPPRESSED_MAIL_TYPES", frozenset({"ready_for_pickup"}))
    def test_queue_guard_retry_after_binding_does_not_send(self) -> None:
        with (
            patch(
                "notifications.email_queue.tasks._prepare_message",
                side_effect=MailTransient("provider tijdelijk weg"),
            ),
            self.assertRaises((MailTransient, Retry)),
        ):
            self.send("ready_for_pickup", {"order_id": self.plain.pk})
        self.bind_gift_to_plain_order()
        self.send("ready_for_pickup", {"order_id": self.plain.pk})
        self.assertEqual(len(mail.outbox), 0)

    def test_plain_ready_mail_still_goes_out(self) -> None:
        self.send("ready_for_pickup", {"order_id": self.plain.pk})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["sam@example.com"])

    def test_confirmation_and_cancellation_of_gift_order_still_go_out(self) -> None:
        self.send("order_confirmation", {"order_id": self.order.pk})
        self.send("order_cancelled", {"order_id": self.order.pk})
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[0].subject, "Je cadeaubroodje is besteld")

    @patch("gifts.services.mail_policy.GIFT_SUPPRESSED_MAIL_TYPES", frozenset({"ready_for_pickup"}))
    def test_routine_mail_without_valid_order_id_fails_closed(self) -> None:
        for context_ids in ({}, {"order_id": str(self.plain.pk)}, {"order_id": True}):
            with self.assertRaises(MailPermanent):
                self.send("ready_for_pickup", context_ids, key=repr(context_ids))
        self.assertEqual(len(mail.outbox), 0)

    def test_customer_preferences_stay_untouched(self) -> None:
        self.send("ready_for_pickup", {"order_id": self.order.pk})
        self.customer.refresh_from_db()
        self.assertTrue(self.customer.baking_reminder_enabled)
        self.assertTrue(self.customer.review_request_enabled)
