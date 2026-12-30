"""Ook een mail die de broker nooit bereikt is zichtbaar en opnieuw verstuurbaar."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from alerts.models import Alert
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from notifications.email_queue.enqueue import enqueue
from notifications.models import FailedOutboundEmail
from orders.models import Order
from orders.services.order_status import OrderStatusService


class EnqueueFailureTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_publish_fout_wordt_duurzaam_bewaard_ook_met_countdown(self) -> None:
        for countdown, method in ((0, "delay"), (5, "apply_async")):
            with (
                self.subTest(countdown=countdown),
                patch(
                    f"notifications.email_queue.enqueue.send_email_task.{method}",
                    side_effect=ConnectionError("broker niet bereikbaar"),
                ),
                self.assertRaises(ConnectionError),
            ):
                enqueue(
                    self.tenant.pk,
                    "order_confirmation",
                    self.customer.email,
                    {"order_id": 42},
                    "order-confirmation:42",
                    countdown=countdown,
                )
        row = FailedOutboundEmail.objects.for_tenant(self.tenant).get()
        self.assertEqual(row.attempts, 2)
        self.assertIsNone(row.resolved_at)
        self.assertEqual(row.context_ids, {"order_id": 42})
        self.assertTrue(
            Alert.objects.filter(tenant=self.tenant, alert_type="mail_dead_letter").exists()
        )

    def test_bevestigingsmarkering_verbergt_mislukte_publicatie_niet(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10"),
            payment_method="mollie",
            status="processing",
        )
        with (
            patch(
                "notifications.email_queue.enqueue.send_email_task.delay",
                side_effect=ConnectionError("offline"),
            ),
            patch(
                "orders.services.order_creation_flow.should_send_baker_email",
                return_value=False,
            ),
        ):
            # De hook is robust (fix-bestelling-aanmaken, 9 dec 2026): de fout wordt
            # gelogd in plaats van naar de balie door te lopen; het foutrecord blijft.
            with (
                self.assertLogs("django", level="ERROR"),
                self.captureOnCommitCallbacks(execute=True),
            ):
                OrderStatusService()._send_processing_emails(order)
            OrderStatusService()._send_processing_emails(order)
        row = FailedOutboundEmail.objects.for_tenant(self.tenant).get()
        self.assertEqual(row.context_ids, {"order_id": order.pk})
        self.assertEqual(row.mail_type, "order_confirmation")

    def test_succesvolle_publicatie_maakt_geen_foutrecord(self) -> None:
        with patch("notifications.email_queue.enqueue.send_email_task.delay"):
            enqueue(
                self.tenant.pk,
                "order_confirmation",
                self.customer.email,
                {"order_id": 42},
                "order-confirmation:42",
            )
        self.assertFalse(FailedOutboundEmail.objects.for_tenant(self.tenant).exists())
