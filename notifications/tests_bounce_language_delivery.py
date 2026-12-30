"""Delivered-check per event en ontvanger, retry houdt de taal (COMMIT_73)."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from typing import Any
from unittest.mock import patch

from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from notifications.bounce_classification import classify_bounce
from notifications.email_queue.enqueue import enqueue
from notifications.email_queue.render_language import CONTEXT_REF_KEY
from notifications.email_queue.tasks import send_email_task
from notifications.models import BounceRetry, EmailDeliveryLog
from notifications.services.bounce_retry import (
    build_retry_key,
    schedule_bounce_retry,
    should_still_send,
)
from notifications.services.communication_context import vastleg_mailcontext

RBL = "your IP 1.2.3.4 is in RBL ... spamcop ..."
KLANT = "klant@example.nl"
KOPIE = "kopie@example.nl"
COMMAND = "notifications.management.commands.process_bounce_retries.enqueue"


class BounceDeliveryLanguageTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.rbl = classify_bounce("550", RBL, "permanent")

    def context(self, key: str, adres: str, language: str = "fr") -> Any:
        self.customer.language_preference = language
        self.customer.save(update_fields=["language_preference"])
        return vastleg_mailcontext(
            tenant=self.tenant, event_key=key, recipient=adres, customer=self.customer
        )

    def bounce(self, adres: str, context: Any = None) -> BounceRetry:
        row = schedule_bounce_retry(
            tenant=self.tenant,
            mail_type="order_confirmation",
            recipient=adres,
            context_ids={"order_id": 42},
            classification=self.rbl,
            now=timezone.now(),
            communication_context=context,
        )
        assert row is not None
        return row

    def delivered(self, adres: str, context: Any = None) -> None:
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email=adres,
            sender_domain="example.nl",
            email_type="order_confirmation",
            order_id=42,
            communication_context=context,
        )

    def due(self, row: BounceRetry) -> None:
        row.next_attempt_at = timezone.now() - timedelta(minutes=1)
        row.save(update_fields=["next_attempt_at"])

    def test_only_the_bounced_recipient_is_retried(self) -> None:
        klant = self.context("bevestiging:42", KLANT)
        kopie = self.bounce(KOPIE, self.context("bevestiging:42", KOPIE))
        self.delivered(KLANT, klant)
        self.assertTrue(should_still_send(kopie))
        self.delivered(KOPIE, kopie.communication_context)
        self.assertFalse(should_still_send(kopie))

    def test_old_event_does_not_suppress_a_new_event(self) -> None:
        self.delivered(KLANT, self.context("bevestiging:42", KLANT))
        nieuw = self.bounce(KLANT, self.context("wijziging:42", KLANT))
        self.assertTrue(should_still_send(nieuw))

    def test_legacy_row_is_suppressed_only_by_its_own_recipient(self) -> None:
        oud = self.bounce(KLANT)
        self.delivered(KOPIE)
        self.assertTrue(should_still_send(oud))
        self.delivered(KLANT.upper())
        self.assertFalse(should_still_send(oud))

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_sweep_resends_in_the_original_language(self) -> None:
        row = self.bounce(KLANT, self.context("bevestiging:42", KLANT))
        self.due(row)
        with patch(COMMAND) as sent:
            call_command("process_bounce_retries", stdout=StringIO())
        kwargs = sent.call_args.kwargs
        self.assertEqual(kwargs["communication_context"], row.communication_context)
        self.assertEqual(kwargs["idempotency_key"], build_retry_key(row))
        captured: list[dict[str, Any]] = []
        with patch.object(send_email_task, "delay", side_effect=lambda **kw: captured.append(kw)):
            enqueue(**kwargs)
        self.assertEqual(captured[0]["context_ids"][CONTEXT_REF_KEY], row.communication_context_id)

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_retry_key_of_another_event_is_refused(self) -> None:
        eerste = self.bounce(KLANT, self.context("bevestiging:42", KLANT))
        ander = self.context("wijziging:42", KLANT)
        key = build_retry_key(eerste)
        assert key is not None
        with self.assertRaises(ValueError):
            enqueue(
                self.tenant.pk,
                "order_confirmation",
                KLANT,
                {"order_id": 42},
                key,
                communication_context=ander,
            )

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_foreign_language_retry_without_flag_stops_without_mail(self) -> None:
        row = self.bounce(KLANT, self.context("bevestiging:42", KLANT, language="fr"))
        self.due(row)
        with patch.object(send_email_task, "delay") as delay:
            call_command("process_bounce_retries", stdout=StringIO())
        delay.assert_not_called()
        row.refresh_from_db()
        self.assertEqual(row.status, BounceRetry.Status.EXHAUSTED)
