"""Spec 34: directe mailservices volgen hetzelfde cadeaubeleid als de cron en de queue.

Bak-, klaar- en reviewmail via een directe service, de herverzendknop in de
backoffice of een dead-letter-resend: voor een cadeauorder gaat er niets uit.
De bevestiging, noodzakelijke mails en dezelfde mails voor een andere order van
dezelfde klant blijven. Klantvoorkeuren worden niet aangeraakt. Alle mail is
lokale capture.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.core import mail
from django.utils import timezone

from branding.models import BrandKit
from gifts.services.mail_policy import GIFT_NO_ROUTINE_MAIL
from gifts.tests_services_order_mail_context import GiftOrderMailBase
from notifications.models import EmailDeliveryLog, FailedOutboundEmail
from notifications.services import (
    send_order_cancelled,
    send_order_confirmation,
    send_order_modified,
    send_pickup_date_changed,
    send_ready_for_pickup,
)
from notifications.services.dead_letter_resend import resend_block_reason
from notifications.services.preferences import (
    send_baking_reminder,
    send_review_google,
    send_review_rating,
)
from notifications.services.resend import ResendNotAllowed, resend_order_email
from orders.api.order_email_serializers import ResendOrderEmailSerializer
from orders.models import Order

ROUTINE_SENDERS = (
    send_baking_reminder,
    send_review_google,
    send_review_rating,
)


class GiftDirectMailBase(GiftOrderMailBase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.customer.email = "sam@example.com"
        self.customer.save(update_fields=["email"])
        self.gift_order = Order.objects.select_related("tenant", "customer").get(pk=self.order.pk)
        self.plain = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=self.pickup_date,
            pickup_location=self.location,
            total=self.order.total,
        )

    def delivered(self, order: Order, email_type: str) -> None:
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            order_id=order.pk,
            email_type=email_type,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="sam@example.com",
            sender_domain="mail.example.com",
            mailgun_event_id=f"evt-{order.pk}-{email_type}",
        )


class GiftDirectServiceTests(GiftDirectMailBase):
    def test_direct_routine_services_send_nothing_for_the_gift_order(self) -> None:
        for sender in ROUTINE_SENDERS:
            self.assertFalse(sender(self.gift_order), sender.__name__)
        self.assertEqual(len(mail.outbox), 0)

    def test_other_order_of_the_same_customer_still_gets_them(self) -> None:
        for sender in ROUTINE_SENDERS:
            self.assertTrue(sender(self.plain), sender.__name__)
        self.assertEqual(len(mail.outbox), len(ROUTINE_SENDERS))

    def test_confirmation_and_necessary_mails_still_go_for_the_gift_order(self) -> None:
        self.assertTrue(send_order_confirmation(self.gift_order))
        self.assertTrue(send_order_modified(self.gift_order))
        self.assertTrue(send_pickup_date_changed(self.gift_order, old_date=self.pickup_date))
        self.assertTrue(send_order_cancelled(self.gift_order))
        # Besluit 26 sep 2026: ook een cadeauklant hoort dat het broodje klaarligt.
        self.assertTrue(send_ready_for_pickup(self.gift_order))
        self.assertEqual(len(mail.outbox), 5)

    def test_customer_preferences_stay_untouched(self) -> None:
        for sender in ROUTINE_SENDERS:
            sender(self.gift_order)
        self.customer.refresh_from_db()
        self.assertTrue(self.customer.baking_reminder_enabled)
        self.assertTrue(self.customer.review_request_enabled)


class GiftResendPolicyTests(GiftDirectMailBase):
    def test_backoffice_resend_refuses_routine_mail_of_gift_order(self) -> None:
        for email_type in ("review_rating",):
            self.delivered(self.gift_order, email_type)
            with self.assertRaisesMessage(ResendNotAllowed, GIFT_NO_ROUTINE_MAIL):
                resend_order_email(self.gift_order, email_type)
            serializer = ResendOrderEmailSerializer(
                data={"email_type": email_type}, context={"order": self.gift_order}
            )
            self.assertFalse(serializer.is_valid())
            self.assertIn(GIFT_NO_ROUTINE_MAIL, str(serializer.errors["email_type"]))
        self.assertEqual(len(mail.outbox), 0)

    @patch("notifications.services.resend.enqueue")
    def test_confirmation_resend_of_gift_order_still_works(self, enqueue: MagicMock) -> None:
        self.delivered(self.gift_order, "order_confirmation")
        serializer = ResendOrderEmailSerializer(
            data={"email_type": "order_confirmation"}, context={"order": self.gift_order}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertTrue(resend_order_email(self.gift_order, "order_confirmation"))
        self.assertEqual(enqueue.call_args.kwargs["mail_type"], "order_confirmation")

    @patch("notifications.services.resend.enqueue")
    def test_gift_order_resend_of_ready_for_pickup_works(self, enqueue: MagicMock) -> None:
        self.delivered(self.gift_order, "ready_for_pickup")
        self.assertTrue(resend_order_email(self.gift_order, "ready_for_pickup"))
        self.assertEqual(enqueue.call_args.kwargs["mail_type"], "ready_for_pickup")

    @patch("notifications.services.resend.enqueue")
    def test_plain_order_resend_of_ready_for_pickup_still_works(self, enqueue: MagicMock) -> None:
        self.delivered(self.plain, "ready_for_pickup")
        self.assertTrue(resend_order_email(self.plain, "ready_for_pickup"))
        self.assertEqual(enqueue.call_args.kwargs["mail_type"], "ready_for_pickup")

    def test_dead_letter_resend_is_blocked_only_for_the_gift_routine_mail(self) -> None:
        def failed(order: Order, mail_type: str) -> FailedOutboundEmail:
            return FailedOutboundEmail.objects.create(
                tenant=self.tenant,
                mail_type=mail_type,
                recipient="sam@example.com",
                context_ids={"order_id": order.pk},
                idempotency_key=f"dl:{order.pk}:{mail_type}",
                failure_reason="MailTransient: test",
            )

        self.assertEqual(
            resend_block_reason(failed(self.gift_order, "baking_reminder")), GIFT_NO_ROUTINE_MAIL
        )
        self.assertIsNone(resend_block_reason(failed(self.gift_order, "ready_for_pickup")))
        self.assertIsNone(resend_block_reason(failed(self.gift_order, "order_confirmation")))
        self.assertIsNone(resend_block_reason(failed(self.plain, "ready_for_pickup")))
