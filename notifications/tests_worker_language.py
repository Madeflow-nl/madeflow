"""Queue-worker rendert in de vastgelegde eventtaal en herstelt altijd (COMMIT_68)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import fakeredis
from django.utils import translation

from core.test_base import TwoTenantTestCase
from notifications.email_queue.render_language import CONTEXT_REF_KEY
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY, send_email_task
from notifications.services.communication_context import vastleg_mailcontext


class WorkerLanguageTests(TwoTenantTestCase):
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
        self.msg_cls = sender.start()
        self.addCleanup(sender.stop)
        self.msg_cls.return_value.anymail_status.message_id = "<id>"
        self.seen: list[str] = []
        self.fail_in: set[str] = set()
        MAIL_TYPE_REGISTRY["_taal_mail"] = self.render
        self.addCleanup(MAIL_TYPE_REGISTRY.pop, "_taal_mail", None)

    def render(self, tenant_id: int, context_ids: dict[str, Any]) -> tuple[str, str, str, str]:
        language = translation.get_language()
        self.seen.append(language)
        if language in self.fail_in:
            raise RuntimeError("render kapot")
        return (f"onderwerp {language}", f"<p>{language}</p>", language, "x@y.nl")

    def context(self, language: str, recipient: str, key: str) -> int:
        self.customer.language_preference = language
        self.customer.save(update_fields=["language_preference"])
        return vastleg_mailcontext(
            tenant=self.tenant, event_key=key, recipient=recipient, customer=self.customer
        ).pk

    def run_task(self, context_ids: dict[str, Any], recipient: str, key: str) -> Any:
        return send_email_task.apply(
            kwargs={
                "tenant_id": self.tenant.pk,
                "mail_type": "_taal_mail",
                "recipient": recipient,
                "context_ids": context_ids,
                "idempotency_key": key,
            },
        )

    def test_fr_exception_then_de_then_legacy_nl_without_language_leak(self) -> None:
        fr = self.context("fr", "a@example.nl", "e1")
        de = self.context("de", "b@example.nl", "e2")
        self.fail_in = {"fr"}
        with translation.override("nl"):
            failed = self.run_task({CONTEXT_REF_KEY: fr}, "a@example.nl", "e1")
            self.assertTrue(failed.failed())
            self.assertEqual(translation.get_language(), "nl")
            self.run_task({CONTEXT_REF_KEY: de}, "b@example.nl", "e2")
            self.run_task({"order_id": 7}, "c@example.nl", "e3")
            self.assertEqual(translation.get_language(), "nl")
        self.assertEqual(self.seen, ["fr", "de", "nl"])
        subjects = [call.kwargs["subject"] for call in self.msg_cls.call_args_list]
        self.assertEqual(subjects, ["onderwerp de", "onderwerp nl"])
        self.assertEqual(self.msg_cls.return_value.send.call_count, 2)

    def test_context_stays_after_profile_change_and_pacing_keeps_the_reference(self) -> None:
        ref = self.context("fr", "a@example.nl", "e1")
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        with (
            patch("notifications.email_queue.tasks.acquire_rate_token", return_value=(False, 3.0)),
            patch("notifications.email_queue.tasks._reenqueue_for_pacing") as pace,
        ):
            self.run_task({CONTEXT_REF_KEY: ref}, "a@example.nl", "e1")
        self.assertEqual(pace.call_args.args[2]["context_ids"], {CONTEXT_REF_KEY: ref})
        self.run_task({CONTEXT_REF_KEY: ref}, "a@example.nl", "e1")
        self.assertEqual(self.seen, ["fr"])

    def test_reference_for_other_recipient_or_tenant_sends_nothing(self) -> None:
        ref = self.context("fr", "a@example.nl", "e1")
        other = vastleg_mailcontext(
            tenant=self.other_tenant, event_key="e9", recipient="a@example.nl"
        ).pk
        cases: tuple[tuple[dict[str, Any], str], ...] = (
            ({CONTEXT_REF_KEY: ref}, "ander@example.nl"),
            ({CONTEXT_REF_KEY: other}, "a@example.nl"),
            ({CONTEXT_REF_KEY: "1"}, "a@example.nl"),
        )
        for index, (context_ids, recipient) in enumerate(cases):
            with self.subTest(context_ids=context_ids):
                result = self.run_task(context_ids, recipient, f"fout-{index}")
                self.assertTrue(result.failed())
        self.assertEqual(self.seen, [])
        self.msg_cls.return_value.send.assert_not_called()

    def test_send_count_matches_successful_renders(self) -> None:
        mock: MagicMock = self.msg_cls.return_value.send
        ref = self.context("en", "a@example.nl", "e1")
        self.run_task({CONTEXT_REF_KEY: ref}, "a@example.nl", "e1")
        self.run_task({CONTEXT_REF_KEY: ref}, "a@example.nl", "e1")
        self.assertEqual((self.seen, mock.call_count), (["en"], 1))
