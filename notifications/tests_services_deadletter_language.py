"""Dead-letter opnieuw aanbieden zonder taalverlies (COMMIT_71)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import fakeredis
from django.test import override_settings
from django.utils import translation

from core.test_base import TwoTenantTestCase
from notifications.communication_models import CommunicationContext
from notifications.email_queue.dead_letter import record_failed_email
from notifications.email_queue.render_language import CONTEXT_REF_KEY
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY, send_email_task
from notifications.models import FailedOutboundEmail
from notifications.services.communication_context import vastleg_mailcontext
from notifications.services.dead_letter_resend import (
    CONTEXT_ONBEKEND,
    CONTEXT_UIT,
    DeadLetterResendNotAllowed,
    resend_block_reason,
    resend_dead_letter,
)

ADRES = "klant@example.nl"


class DeadLetterLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        fake = fakeredis.FakeRedis()
        for target, value in (
            ("notifications.email_queue.tasks.get_redis", fake),
            ("notifications.email_queue.tasks.acquire_rate_token", (True, 0.0)),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        sender = patch("notifications.email_queue.tasks.EmailMultiAlternatives")
        sender.start().return_value.anymail_status.message_id = "<id>"
        self.addCleanup(sender.stop)
        self.seen: list[str] = []
        MAIL_TYPE_REGISTRY["_taal_mail"] = self.render
        self.addCleanup(MAIL_TYPE_REGISTRY.pop, "_taal_mail", None)
        self.sent: list[dict[str, Any]] = []
        capture = patch.object(send_email_task, "delay", side_effect=self.sent_kwargs)
        capture.start()
        self.addCleanup(capture.stop)

    def sent_kwargs(self, **kwargs: Any) -> None:
        self.sent.append(kwargs)

    def render(self, tenant_id: int, context_ids: dict[str, Any]) -> tuple[str, str, str, str]:
        language = translation.get_language()
        self.seen.append(language)
        return (f"onderwerp {language}", f"<p>{language}</p>", language, ADRES)

    def dead_letter(self, key: str, language: str | None) -> FailedOutboundEmail:
        context_ids: dict[str, Any] = {"order_id": 7}
        if language is not None:
            self.customer.language_preference = language
            self.customer.save(update_fields=["language_preference"])
            context = vastleg_mailcontext(
                tenant=self.tenant, event_key=key, recipient=ADRES, customer=self.customer
            )
            context_ids[CONTEXT_REF_KEY] = context.pk
        return record_failed_email(
            tenant_id=self.tenant.pk,
            mail_type="_taal_mail",
            recipient=ADRES,
            context_ids=context_ids,
            idempotency_key=key,
            failure_reason="SMTPError: tijdelijk",
        )

    def run_sent(self) -> None:
        with translation.override("nl"):
            for kwargs in self.sent:
                send_email_task.run(**kwargs)
            self.assertEqual(translation.get_language(), "nl")

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_resend_after_language_change_keeps_original_language(self) -> None:
        failed = self.dead_letter("e1", "fr")
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        resend_dead_letter(failed)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(
            self.sent[0]["context_ids"][CONTEXT_REF_KEY], failed.context_ids[CONTEXT_REF_KEY]
        )
        self.run_sent()
        self.assertEqual(self.seen, ["fr"])

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_repeat_is_not_a_new_logical_event(self) -> None:
        failed = self.dead_letter("e2", "fr")
        resend_dead_letter(failed)
        with self.assertRaises(DeadLetterResendNotAllowed):
            resend_dead_letter(failed)
        again = self.dead_letter("e2", "de")
        self.assertEqual((again.pk, again.attempts), (failed.pk, 2))
        self.assertEqual(again.context_ids, failed.context_ids)
        self.assertEqual(CommunicationContext.objects.filter(event_key="e2").count(), 1)
        self.assertEqual(len(self.sent), 1)

    def test_old_payload_without_reference_resends_in_dutch(self) -> None:
        failed = self.dead_letter("e3", None)
        resend_dead_letter(failed)
        self.assertNotIn(CONTEXT_REF_KEY, self.sent[0]["context_ids"])
        self.run_sent()
        self.assertEqual(self.seen, ["nl"])

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_foreign_or_broken_reference_is_refused_without_mail(self) -> None:
        self.other_customer.language_preference = "fr"
        self.other_customer.save(update_fields=["language_preference"])
        vreemd = vastleg_mailcontext(
            tenant=self.other_tenant, event_key="e4", recipient=ADRES, customer=self.other_customer
        )
        for ref in (vreemd.pk, "abc", -4):
            with self.subTest(ref=ref):
                failed = self.dead_letter(f"e4-{ref}", None)
                failed.context_ids = {"order_id": 7, CONTEXT_REF_KEY: ref}
                failed.save(update_fields=["context_ids"])
                self.assertEqual(resend_block_reason(failed), CONTEXT_ONBEKEND)
                with self.assertRaises(DeadLetterResendNotAllowed):
                    resend_dead_letter(failed)
        self.assertEqual(self.sent, [])

    def test_non_dutch_resend_waits_for_the_rollout_flag(self) -> None:
        with override_settings(MAIL_CONTEXT_EMISSION=True):
            failed = self.dead_letter("e5", "fr")
        self.assertEqual(resend_block_reason(failed), CONTEXT_UIT)
        with self.assertRaises(DeadLetterResendNotAllowed):
            resend_dead_letter(failed)
        self.assertEqual(self.sent, [])
        self.assertIsNone(FailedOutboundEmail.objects.get(pk=failed.pk).resolved_at)
