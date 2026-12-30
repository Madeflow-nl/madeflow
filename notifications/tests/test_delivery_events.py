"""Tests voor de provider-agnostische afleverevent-kern (C7a).

`record_delivery_event` is de gedeelde helper achter de Mailgun-webhook en de
Postmark-tracking-listener: het slaat een EmailDeliveryLog op (idempotent) en
voedt de bestaande alert/retry-logica.
"""

from __future__ import annotations

from unittest.mock import patch

from alerts.models import Alert
from core.test_base import MadeFlowTestCase
from notifications.delivery_events import record_delivery_event
from notifications.models import EmailDeliveryLog


class RecordDeliveryEventTests(MadeFlowTestCase):
    def test_delivered_maakt_log_zonder_alert(self) -> None:
        log = record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="bakery.test",
            email_type="order_confirmation",
            provider_event_id="pm-1",
        )
        assert log is not None
        self.assertEqual(log.event_type, EmailDeliveryLog.EventType.DELIVERED)
        self.assertEqual(log.provider_event_id, "pm-1")
        self.assertEqual(log.mailgun_event_id, "")

    def test_dedup_op_provider_event_id_levert_een_rij(self) -> None:
        first = record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="bakery.test",
            provider_event_id="pm-dup",
        )
        second = record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="bakery.test",
            provider_event_id="pm-dup",
        )
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(EmailDeliveryLog.objects.filter(provider_event_id="pm-dup").count(), 1)

    def test_race_duplicate_returns_none_not_integrityerror(self) -> None:
        # Twee identieke events tegelijk: de .exists()-precheck mist de net-
        # aangemaakte rij, dus de create botst op de unique-constraint. Het vangnet
        # behandelt dat als duplicaat (None) i.p.v. een transiente 500 te gooien.
        first = record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="bakery.test",
            provider_event_id="pm-race",
        )
        self.assertIsNotNone(first)

        with patch.object(EmailDeliveryLog.objects, "filter") as mock_filter:
            mock_filter.return_value.exists.return_value = False  # simuleer de race-window
            second = record_delivery_event(
                tenant=self.tenant,
                event_type=EmailDeliveryLog.EventType.DELIVERED,
                recipient_email="klant@example.com",
                sender_domain="bakery.test",
                provider_event_id="pm-race",
            )

        self.assertIsNone(second)
        self.assertEqual(EmailDeliveryLog.objects.filter(provider_event_id="pm-race").count(), 1)

    def test_dedup_op_mailgun_event_id_levert_een_rij(self) -> None:
        record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="bakery.test",
            mailgun_event_id="mg-dup",
        )
        second = record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="bakery.test",
            mailgun_event_id="mg-dup",
        )
        self.assertIsNone(second)
        self.assertEqual(EmailDeliveryLog.objects.filter(mailgun_event_id="mg-dup").count(), 1)

    def test_permanent_fail_roept_bounce_alert(self) -> None:
        with patch("notifications.delivery_events.create_bounce_alert") as mock_alert:
            record_delivery_event(
                tenant=self.tenant,
                event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL,
                recipient_email="klant@example.com",
                sender_domain="bakery.test",
                provider_event_id="pm-bounce",
                error_code="550",
                error_message="mailbox does not exist",
                severity="permanent",
            )
        mock_alert.assert_called_once()

    def test_complained_roept_spam_alert(self) -> None:
        with patch("notifications.delivery_events.create_spam_complaint_alert") as mock_alert:
            record_delivery_event(
                tenant=self.tenant,
                event_type=EmailDeliveryLog.EventType.COMPLAINED,
                recipient_email="klant@example.com",
                sender_domain="bakery.test",
                provider_event_id="pm-spam",
            )
        mock_alert.assert_called_once()

    def test_delivered_roept_resolve_bounce_retry(self) -> None:
        with patch("notifications.delivery_events.resolve_bounce_retry") as mock_resolve:
            record_delivery_event(
                tenant=self.tenant,
                event_type=EmailDeliveryLog.EventType.DELIVERED,
                recipient_email="klant@example.com",
                sender_domain="bakery.test",
                email_type="order_confirmation",
                provider_event_id="pm-ok",
            )
        mock_resolve.assert_called_once()

    def test_error_code_wordt_afgekapt_op_20(self) -> None:
        log = record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL,
            recipient_email="klant@example.com",
            sender_domain="bakery.test",
            provider_event_id="pm-long",
            error_code="x" * 40,
        )
        assert log is not None
        self.assertEqual(len(log.error_code), 20)

    def test_log_is_tenant_gescoped(self) -> None:
        log = record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="bakery.test",
            provider_event_id="pm-scope",
        )
        assert log is not None
        self.assertEqual(log.tenant, self.tenant)
        self.assertTrue(EmailDeliveryLog.objects.for_tenant(self.tenant).filter(pk=log.pk).exists())
        # Geen Alert-lek: een DELIVERED maakt geen alert aan.
        self.assertFalse(Alert.objects.filter(tenant=self.tenant).exists())
