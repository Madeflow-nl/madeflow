"""Queue draagt de duurzame mailcontext mee, achter een uitrolvlag (COMMIT_69)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import fakeredis
from django.test import override_settings
from django.utils import translation

from core.test_base import TwoTenantTestCase
from notifications.email_queue.enqueue import enqueue
from notifications.email_queue.render_language import CONTEXT_REF_KEY
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY, send_email_task
from notifications.services.communication_context import vastleg_mailcontext

ADRES = "klant@example.nl"


class EnqueueLanguageTests(TwoTenantTestCase):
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
        MAIL_TYPE_REGISTRY["_taal_mail"] = self.render
        self.addCleanup(MAIL_TYPE_REGISTRY.pop, "_taal_mail", None)
        self.sent: list[dict[str, Any]] = []
        for name in ("delay", "apply_async"):
            capture = patch.object(send_email_task, name, side_effect=self.capture(name))
            capture.start()
            self.addCleanup(capture.stop)

    def capture(self, name: str) -> Any:
        def record(*args: Any, **kwargs: Any) -> None:
            self.sent.append(kwargs["kwargs"] if name == "apply_async" else kwargs)

        return record

    def render(self, tenant_id: int, context_ids: dict[str, Any]) -> tuple[str, str, str, str]:
        language = translation.get_language()
        self.seen.append(language)
        return (f"onderwerp {language}", f"<p>{language}</p>", language, ADRES)

    def context(self, language: str, key: str, tenant: Any = None, adres: str = ADRES) -> Any:
        customer = self.customer if tenant is None else self.other_customer
        customer.language_preference = language
        customer.save(update_fields=["language_preference"])
        return vastleg_mailcontext(
            tenant=tenant or self.tenant, event_key=key, recipient=adres, customer=customer
        )

    def send(self, key: str, **extra: Any) -> None:
        enqueue(self.tenant.pk, "_taal_mail", ADRES, {"order_id": 7}, key, **extra)

    def run_sent(self) -> None:
        with translation.override("nl"):
            for kwargs in self.sent:
                send_email_task.run(**kwargs)
            self.assertEqual(translation.get_language(), "nl")

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_fr_context_travels_through_queue_and_pacing(self) -> None:
        fr = self.context("fr", "e1")
        self.send("e1", communication_context=fr)
        de = self.context("de", "e2")
        self.send("e2", communication_context=de, countdown=3.0)
        self.assertEqual(
            [kwargs["context_ids"] for kwargs in self.sent],
            [{"order_id": 7, CONTEXT_REF_KEY: fr.pk}, {"order_id": 7, CONTEXT_REF_KEY: de.pk}],
        )
        self.run_sent()
        self.run_sent()  # een herhaalde levering verstuurt niets extra
        self.assertEqual(self.seen, ["fr", "de"])
        self.assertEqual(self.msg_cls.return_value.send.call_count, 2)

    def test_flag_off_keeps_old_nl_payload_and_blocks_non_dutch(self) -> None:
        self.send("e1")
        nl = self.context("nl", "e2")
        self.send("e2", communication_context=nl)
        self.assertEqual(
            [kwargs["context_ids"] for kwargs in self.sent], [{"order_id": 7}, {"order_id": 7}]
        )
        fr = self.context("fr", "e3")
        with self.assertRaises(ValueError):
            self.send("e3", communication_context=fr)
        self.assertEqual(len(self.sent), 2)
        self.run_sent()
        self.assertEqual(self.seen, ["nl", "nl"])

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_foreign_or_mismatched_context_is_refused_before_enqueue(self) -> None:
        other_tenant = self.context("fr", "e1", tenant=self.other_tenant)
        wrong_event = self.context("fr", "e2")
        wrong_recipient = self.context("fr", "e3", adres="ander@example.nl")
        for key, context in (("e1", other_tenant), ("e9", wrong_event), ("e3", wrong_recipient)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.send(key, communication_context=context)
        with self.assertRaises(ValueError):
            enqueue(self.tenant.pk, "_taal_mail", ADRES, {CONTEXT_REF_KEY: wrong_event.pk}, "e2")
        self.assertEqual(self.sent, [])
