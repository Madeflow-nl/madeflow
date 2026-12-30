"""Tests voor de provider-agnostische Anymail tracking-webhook (Postmark, C7b).

Dekt: fail-closed zonder/met fout secret (400, geen log), event->log-mapping per
Postmark-type (delivery/bounce/softbounce/complaint), dedup, en tenant-resolutie
via metadata. De ontvangkant deelt `record_delivery_event` met de Mailgun-route.
"""

from __future__ import annotations

import base64
import json
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import Client, override_settings

from alerts.models import Alert
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from notifications.models import BounceRetry, EmailDeliveryLog

WEBHOOK_URL = "/notifications/webhooks/postmark/"
SECRET = "hooky:s3cret"  # noqa: S105
GOOD_AUTH = "Basic " + base64.b64encode(SECRET.encode()).decode()
BAD_AUTH = "Basic " + base64.b64encode(b"hooky:wrong").decode()


@override_settings(ANYMAIL={"WEBHOOK_SECRET": SECRET})
class PostmarkTrackingWebhookTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.anon = Client()

    def _post(self, payload: dict[str, Any], auth: str | None = GOOD_AUTH) -> Any:
        extra: dict[str, Any] = {"content_type": "application/json"}
        if auth is not None:
            extra["HTTP_AUTHORIZATION"] = auth
        return self.anon.post(WEBHOOK_URL, json.dumps(payload), **extra)

    def _meta(self, **over: str) -> dict[str, str]:
        meta = {"tenant_id": str(self.tenant.pk), "email_type": "order_confirmation"}
        meta.update(over)
        return meta

    def _delivery(self, **over: Any) -> dict[str, Any]:
        payload = {
            "RecordType": "Delivery",
            "MessageID": "msg-deliver-1",
            "Recipient": "klant@example.com",
            "Metadata": self._meta(),
        }
        payload.update(over)
        return payload

    def _bounce(self, bounce_type: str = "HardBounce", **over: Any) -> dict[str, Any]:
        payload = {
            "RecordType": "Bounce",
            "Type": bounce_type,
            "TypeCode": 1,
            "ID": 99001,
            "MessageID": "msg-bounce-1",
            "Email": "klant@example.com",
            "Description": "The server was unable to deliver your message.",
            "Metadata": self._meta(),
        }
        payload.update(over)
        return payload

    def _complaint(self, **over: Any) -> dict[str, Any]:
        payload = {
            "RecordType": "SpamComplaint",
            "Type": "SpamComplaint",
            "ID": 99002,
            "MessageID": "msg-spam-1",
            "Email": "klant@example.com",
            "Metadata": self._meta(),
        }
        payload.update(over)
        return payload

    # --- happy path: event -> log ---------------------------------------------

    def test_delivery_creates_delivered_log(self) -> None:
        resp = self._post(self._delivery())
        self.assertEqual(resp.status_code, 200)
        log = EmailDeliveryLog.objects.get(tenant=self.tenant)
        self.assertEqual(log.event_type, EmailDeliveryLog.EventType.DELIVERED)
        self.assertEqual(log.mailgun_event_id, "")
        self.assertNotEqual(log.provider_event_id, "")

    def test_hard_bounce_creates_permanent_log_and_alert(self) -> None:
        resp = self._post(self._bounce("HardBounce"))
        self.assertEqual(resp.status_code, 200)
        log = EmailDeliveryLog.objects.get(tenant=self.tenant)
        self.assertEqual(log.event_type, EmailDeliveryLog.EventType.PERMANENT_FAIL)
        self.assertEqual(log.provider_event_id, "99001")
        # C8-contract: de gestructureerde Postmark-Type landt in error_code.
        self.assertEqual(log.error_code, "HardBounce")
        self.assertTrue(
            Alert.objects.filter(tenant=self.tenant, alert_type="email_hard_bounce").exists()
        )

    def test_soft_bounce_is_temporary(self) -> None:
        resp = self._post(self._bounce("SoftBounce"))
        self.assertEqual(resp.status_code, 200)
        log = EmailDeliveryLog.objects.get(tenant=self.tenant)
        self.assertEqual(log.event_type, EmailDeliveryLog.EventType.TEMPORARY_FAIL)

    def test_spam_complaint_creates_complaint_log_and_alert(self) -> None:
        resp = self._post(self._complaint())
        self.assertEqual(resp.status_code, 200)
        log = EmailDeliveryLog.objects.get(tenant=self.tenant)
        self.assertEqual(log.event_type, EmailDeliveryLog.EventType.COMPLAINED)
        self.assertTrue(
            Alert.objects.filter(tenant=self.tenant, alert_type="email_spam_complaint").exists()
        )

    # --- dedup ----------------------------------------------------------------

    def test_duplicate_event_creates_one_log(self) -> None:
        self.assertEqual(self._post(self._bounce()).status_code, 200)
        self.assertEqual(self._post(self._bounce()).status_code, 200)
        self.assertEqual(EmailDeliveryLog.objects.filter(provider_event_id="99001").count(), 1)

    # --- fail-closed ----------------------------------------------------------

    def test_missing_secret_is_rejected_no_log(self) -> None:
        # Lege WEBHOOK_SECRET -> Anymail is fail-OPEN; onze subclass weigert hard.
        with override_settings(ANYMAIL={}):
            resp = self._post(self._delivery(), auth=None)
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(EmailDeliveryLog.objects.exists())

    def test_wrong_secret_is_rejected_no_log(self) -> None:
        resp = self._post(self._delivery(), auth=BAD_AUTH)
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(EmailDeliveryLog.objects.exists())

    def test_no_auth_header_is_rejected_no_log(self) -> None:
        resp = self._post(self._delivery(), auth=None)
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(EmailDeliveryLog.objects.exists())

    # --- tenant-resolutie -----------------------------------------------------

    def test_event_without_tenant_metadata_creates_no_log(self) -> None:
        payload = self._delivery(Metadata={"email_type": "order_confirmation"})
        resp = self._post(payload)
        # Anymail accepteert (200), maar zonder herleidbare tenant slaan we niets op.
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(EmailDeliveryLog.objects.exists())

    def test_log_is_scoped_to_metadata_tenant(self) -> None:
        self._post(self._delivery())
        log = EmailDeliveryLog.objects.get()
        self.assertEqual(log.tenant, self.tenant)


@override_settings(ANYMAIL={"WEBHOOK_SECRET": SECRET})
@patch("notifications.services.send_email", return_value=True)
class PostmarkTrackingBounceRetryTests(MadeFlowTestCase):
    """Migratie-kernwaarde: de RBL-auto-retry werkt end-to-end via Postmark.

    Een Postmark `Blocked` (RBL/sender-block) -> VERZENDER_GEBLOKKEERD ->
    BounceRetry SCHEDULED; een latere geslaagde bezorging lost 'm op. Parallel
    aan de bestaande Mailgun-keten (test_bounce_retry_webhook).
    """

    def setUp(self) -> None:
        super().setUp()
        self.anon = Client()

    def _post(self, payload: dict[str, Any]) -> Any:
        return self.anon.post(
            WEBHOOK_URL,
            json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION=GOOD_AUTH,
        )

    def _meta(self) -> dict[str, str]:
        return {
            "tenant_id": str(self.tenant.pk),
            "email_type": "order_confirmation",
            "order_id": "42",
        }

    def _blocked(self) -> dict[str, Any]:
        return {
            "RecordType": "Bounce",
            "Type": "Blocked",
            "TypeCode": 100006,
            "ID": 70001,
            "MessageID": "msg-blk-1",
            "Email": "klant@example.com",
            "Description": "Recipient has been blocked.",
            "Metadata": self._meta(),
        }

    def _delivered(self) -> dict[str, Any]:
        return {
            "RecordType": "Delivery",
            "MessageID": "msg-deliv-1",
            "Recipient": "klant@example.com",
            "Metadata": self._meta(),
        }

    def test_blocked_schedules_retry_no_customer_flag(self, _send: MagicMock) -> None:
        self.assertEqual(self._post(self._blocked()).status_code, 200)
        row = BounceRetry.objects.get()
        self.assertEqual(row.status, BounceRetry.Status.SCHEDULED)
        self.assertEqual(row.context_ids, {"order_id": 42})
        # RBL/Blocked ligt aan onze verzendkant: klant NIET flaggen.
        self.assertFalse(Customer.objects.filter(tenant=self.tenant, email_invalid=True).exists())

    def test_delivered_resolves_scheduled_retry(self, _send: MagicMock) -> None:
        self._post(self._blocked())
        self.assertEqual(BounceRetry.objects.get().status, BounceRetry.Status.SCHEDULED)

        self.assertEqual(self._post(self._delivered()).status_code, 200)
        row = BounceRetry.objects.get()
        self.assertEqual(row.status, BounceRetry.Status.RESOLVED)
        self.assertIsNone(row.next_attempt_at)


@override_settings(ANYMAIL={"WEBHOOK_SECRET": SECRET})
@patch("notifications.services.send_email", return_value=True)
class PostmarkTrackingRawFieldsTests(MadeFlowTestCase):
    """De ruwe SMTP-respons en het bericht-id moeten bewaard blijven.

    Postmark's `Description` is boilerplate per bounce-type en voor elke
    SoftBounce identiek; de werkelijke reden staat in `Details`. Zonder dat veld
    is een RBL-blokkade aan onze verzendkant niet te onderscheiden van een volle
    mailbox bij de klant. `MessageID` is per mail gelijk en koppelt de bounce aan
    een eventuele latere bezorging van diezelfde mail.
    """

    RBL_DETAILS = (
        "smtp; 554 5.7.1 Service unavailable; Client host [203.0.113.215] "
        "blocked using bl.spamcop.net"
    )
    SOFT_BOILERPLATE = (
        "Unable to temporarily deliver message (i.e. mailbox full, account "
        "disabled, exceeds quota, out of disk space)."
    )

    def setUp(self) -> None:
        super().setUp()
        self.anon = Client()

    def _post(self, payload: dict[str, Any]) -> Any:
        return self.anon.post(
            WEBHOOK_URL,
            json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION=GOOD_AUTH,
        )

    def _meta(self) -> dict[str, str]:
        return {"tenant_id": str(self.tenant.pk), "email_type": "ready_for_pickup"}

    def test_bounce_bewaart_de_echte_smtp_respons_naast_de_boilerplate(
        self, _send: MagicMock
    ) -> None:
        self._post(
            {
                "RecordType": "Bounce",
                "Type": "SoftBounce",
                "TypeCode": 4096,
                "ID": 2751449849,
                "MessageID": "msg-rbl-1",
                "Email": "klant@example.com",
                "Description": self.SOFT_BOILERPLATE,
                "Details": self.RBL_DETAILS,
                "Metadata": self._meta(),
            }
        )
        log = EmailDeliveryLog.objects.get()
        self.assertEqual(log.mta_response, self.RBL_DETAILS)
        self.assertIn("spamcop", log.mta_response)
        # error_message blijft de boilerplate dragen: bestaande lezers (UI,
        # digest) veranderen niet mee in deze stap.
        self.assertEqual(log.error_message, self.SOFT_BOILERPLATE)

    def test_bounce_en_bezorging_van_dezelfde_mail_delen_het_bericht_id(
        self, _send: MagicMock
    ) -> None:
        self._post(
            {
                "RecordType": "Bounce",
                "Type": "SoftBounce",
                "TypeCode": 4096,
                "ID": 2708987571,
                "MessageID": "msg-tweeling-1",
                "Email": "klant@example.com",
                "Description": self.SOFT_BOILERPLATE,
                "Details": "smtp; 451 4.7.1 Please try again later",
                "Metadata": self._meta(),
            }
        )
        self._post(
            {
                "RecordType": "Delivery",
                "MessageID": "msg-tweeling-1",
                "Recipient": "klant@example.com",
                "Metadata": self._meta(),
            }
        )
        ids = set(EmailDeliveryLog.objects.values_list("provider_message_id", flat=True))
        self.assertEqual(ids, {"msg-tweeling-1"})
        self.assertEqual(EmailDeliveryLog.objects.count(), 2)

    def test_bounce_zonder_details_laat_het_veld_leeg_zonder_te_breken(
        self, _send: MagicMock
    ) -> None:
        self._post(
            {
                "RecordType": "Bounce",
                "Type": "HardBounce",
                "TypeCode": 1,
                "ID": 60002,
                "MessageID": "msg-geen-details",
                "Email": "klant@example.com",
                "Description": "The server was unable to deliver your message.",
                "Metadata": self._meta(),
            }
        )
        log = EmailDeliveryLog.objects.get()
        self.assertEqual(log.mta_response, "")
        self.assertEqual(log.provider_message_id, "msg-geen-details")
