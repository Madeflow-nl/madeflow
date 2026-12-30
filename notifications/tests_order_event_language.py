"""Orderbevestiging en statusmails leveren hun eventcontext (COMMIT_74)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from notifications.communication_models import CommunicationContext
from notifications.email_queue.enqueue import enqueue
from notifications.email_queue.render_language import CONTEXT_REF_KEY
from notifications.email_queue.tasks import send_email_task
from orders.models import Order, PickupLocation
from orders.services._order_confirmation_email import enqueue_order_confirmation
from orders.services._order_status_email import (
    enqueue_new_order_notification,
    enqueue_order_cancelled,
    enqueue_order_shipped,
)

BEVESTIGING = "orders.services._order_confirmation_email.enqueue"
STATUS = "orders.services._order_status_email.enqueue"


class OrderEventLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.notification_preference = "email"
        self.tenant.save()
        self.customer.email = "klant@example.nl"
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["email", "language_preference"])
        location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.50"),
            pickup_date=timezone.localdate() + timedelta(days=5),
            pickup_location=location,
            language="fr",
        )

    def run_helper(self, target: str, helper: Any) -> dict[str, Any]:
        with patch(target) as sent, self.captureOnCommitCallbacks(execute=True):
            helper(self.order)
        return dict(sent.call_args.kwargs)

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_confirmation_and_status_mails_use_the_order_language(self) -> None:
        for target, helper in (
            (BEVESTIGING, enqueue_order_confirmation),
            (STATUS, enqueue_order_shipped),
            (STATUS, enqueue_order_cancelled),
        ):
            with self.subTest(helper=helper.__name__):
                kwargs = self.run_helper(target, helper)
                context = kwargs["communication_context"]
                self.assertEqual(context.language, "fr")
                self.assertEqual(context.event_key, kwargs["idempotency_key"])
                self.assertEqual(context.recipient, "klant@example.nl")

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_retry_gets_the_identical_context(self) -> None:
        eerste = self.run_helper(BEVESTIGING, enqueue_order_confirmation)
        self.customer.language_preference = "en"
        self.customer.save(update_fields=["language_preference"])
        tweede = self.run_helper(BEVESTIGING, enqueue_order_confirmation)
        self.assertEqual(eerste["communication_context"].pk, tweede["communication_context"].pk)
        self.assertEqual(CommunicationContext.objects.count(), 1)

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_baker_mailbox_gets_the_tenant_language_not_the_order_language(self) -> None:
        kwargs = self.run_helper(STATUS, enqueue_new_order_notification)
        context = kwargs["communication_context"]
        self.assertEqual((context.recipient, context.language), ("bakker@example.nl", "nl"))

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_without_rollout_flag_the_mail_still_goes_in_dutch(self) -> None:
        kwargs = self.run_helper(BEVESTIGING, enqueue_order_confirmation)
        self.assertIsNone(kwargs["communication_context"])
        self.assertEqual(CommunicationContext.objects.get().language, "fr")

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_real_queue_carries_the_context_reference(self) -> None:
        kwargs = self.run_helper(BEVESTIGING, enqueue_order_confirmation)
        delay = MagicMock()
        with patch.object(send_email_task, "delay", delay):
            enqueue(**kwargs)
        context_ids = delay.call_args.kwargs["context_ids"]
        self.assertEqual(context_ids[CONTEXT_REF_KEY], kwargs["communication_context"].pk)
