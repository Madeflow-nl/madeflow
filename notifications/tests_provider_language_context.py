"""Providertracking houdt de mailcontext vast, zonder spoofing (COMMIT_70)."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase
from notifications.email_queue.render_language import CONTEXT_REF_KEY
from notifications.email_queue.tasks import _prepare_message
from notifications.models import EmailDeliveryLog
from notifications.provider_metadata import CONTEXT_REF_FIELD, MAX_FIELD_NAME_LENGTH
from notifications.services.communication_context import vastleg_mailcontext
from notifications.tests.test_mailgun_webhook import SIGNING_KEY, _make_payload
from notifications.tests.test_mailgun_webhook import WEBHOOK_URL as MAILGUN_URL
from notifications.tests.test_tracking_webhook import GOOD_AUTH, SECRET
from notifications.tests.test_tracking_webhook import WEBHOOK_URL as POSTMARK_URL

ADRES = "klant@example.com"


@override_settings(ANYMAIL={"WEBHOOK_SECRET": SECRET}, MAILGUN_WEBHOOK_SIGNING_KEY=SIGNING_KEY)
@patch("notifications.services.send_email", return_value=True)
class ProviderLanguageContextTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.anon = Client()
        self.context = vastleg_mailcontext(
            tenant=self.tenant, event_key="bevestiging-1", recipient=ADRES, customer=self.customer
        )

    def postmark(self, meta: dict[str, str], message_id: str = "m-1") -> EmailDeliveryLog:
        payload = {
            "RecordType": "Delivery",
            "MessageID": message_id,
            "Recipient": ADRES,
            "Metadata": {"tenant_id": str(self.tenant.pk), "email_type": "x", **meta},
        }
        response = self.anon.post(
            POSTMARK_URL,
            json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION=GOOD_AUTH,
        )
        self.assertEqual(response.status_code, 200)
        log: EmailDeliveryLog = EmailDeliveryLog.objects.get(provider_message_id=message_id)
        return log

    def mailgun(self, extra: dict[str, str], event_id: str = "evt-1") -> EmailDeliveryLog:
        payload: dict[str, Any] = _make_payload(
            event="delivered", tenant_id=str(self.tenant.pk), event_id=event_id, recipient=ADRES
        )
        payload["event-data"]["user-variables"].update(extra)
        response = self.anon.post(MAILGUN_URL, json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        return EmailDeliveryLog.objects.get(mailgun_event_id=event_id)

    def test_queue_metadata_carries_the_reference_only_when_present(self, _send: Any) -> None:
        def renderer(tenant_id: int, ids: dict[str, Any]) -> tuple[str, str, str, str]:
            return ("s", "<p>h</p>", "t", "a@b.nl")

        def metadata(context_ids: dict[str, Any]) -> dict[str, str]:
            message = _prepare_message(renderer, self.tenant.pk, "x", ADRES, context_ids)
            return dict(message.metadata)  # type: ignore[attr-defined]

        with_ref = metadata({CONTEXT_REF_KEY: self.context.pk})
        self.assertEqual(with_ref[CONTEXT_REF_FIELD], str(self.context.pk))
        # Postmark weigert de mail (422) bij een veldnaam van meer dan 20 tekens; de
        # interne sleutel uit context_ids (24 tekens) mag dus niet als veldnaam mee.
        self.assertNotIn(CONTEXT_REF_KEY, with_ref)
        self.assertLessEqual(max(map(len, with_ref)), MAX_FIELD_NAME_LENGTH)
        self.assertNotIn(CONTEXT_REF_FIELD, metadata({"order_id": 3}))

    def test_signed_new_and_legacy_events_link_or_stay_empty(self, _send: Any) -> None:
        new = self.postmark({CONTEXT_REF_FIELD: str(self.context.pk)})
        self.assertEqual(new.communication_context_id, self.context.pk)
        # Een event van een mail die nog met de oude veldnaam is verstuurd blijft koppelen.
        old_name = self.postmark({CONTEXT_REF_KEY: str(self.context.pk)}, message_id="m-oud")
        self.assertEqual(old_name.communication_context_id, self.context.pk)
        legacy = self.postmark({}, message_id="m-2")
        self.assertIsNone(legacy.communication_context_id)
        via_mailgun = self.mailgun({CONTEXT_REF_KEY: str(self.context.pk)})
        self.assertEqual(via_mailgun.communication_context_id, self.context.pk)
        self.assertIsNone(self.mailgun({}, event_id="evt-2").communication_context_id)
        new_name = self.mailgun({CONTEXT_REF_FIELD: str(self.context.pk)}, event_id="evt-3")
        self.assertEqual(new_name.communication_context_id, self.context.pk)

    def test_foreign_or_spoofed_reference_is_never_linked(self, _send: Any) -> None:
        other = vastleg_mailcontext(
            tenant=self.other_tenant,
            event_key="bevestiging-1",
            recipient=ADRES,
            customer=self.other_customer,
        )
        andere_ontvanger = vastleg_mailcontext(
            tenant=self.tenant, event_key="bevestiging-2", recipient="ander@example.com"
        )
        for n, ref in enumerate((other.pk, andere_ontvanger.pk, "abc", "-4")):
            with self.subTest(ref=ref):
                log = self.postmark({CONTEXT_REF_KEY: str(ref)}, message_id=f"s-{n}")
                self.assertIsNone(log.communication_context_id)
        self.assertIsNone(
            self.mailgun(
                {CONTEXT_REF_KEY: str(other.pk)}, event_id="evt-9"
            ).communication_context_id
        )

    def test_repeated_event_stays_idempotent(self, _send: Any) -> None:
        self.mailgun({CONTEXT_REF_KEY: str(self.context.pk)})
        payload: dict[str, Any] = _make_payload(
            event="delivered", tenant_id=str(self.tenant.pk), event_id="evt-1", recipient=ADRES
        )
        payload["event-data"]["user-variables"][CONTEXT_REF_KEY] = str(self.context.pk)
        self.anon.post(MAILGUN_URL, json.dumps(payload), content_type="application/json")
        self.assertEqual(EmailDeliveryLog.objects.filter(mailgun_event_id="evt-1").count(), 1)
        self.assertEqual(self.context.delivery_logs.count(), 1)
