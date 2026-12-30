"""Tests voor de email-queue: healthcheck, enqueue, idempotency, classifier.

Draait met `CELERY_TASK_ALWAYS_EAGER=True` zodat tasks synchroon in-process
runnen. Idempotency-tests gebruiken `fakeredis` om Redis-SETNX-gedrag na te
doen zonder echte broker.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import fakeredis
from anymail.exceptions import AnymailRequestsAPIError
from django.test import SimpleTestCase, override_settings

from core.constants import MADEFLOW_LOGO_URL
from notifications.email_queue import enqueue
from notifications.email_queue.healthcheck import healthcheck
from notifications.email_queue.tasks import (
    MAIL_TYPE_REGISTRY,
    _claim_idempotency,
    _idempotency_key,
    _parse_retry_after_seconds,
    send_email_task,
)


@override_settings(CELERY_TASK_ALWAYS_EAGER=True, CELERY_TASK_EAGER_PROPAGATES=True)
class HealthcheckTaskTests(SimpleTestCase):
    def test_healthcheck_returns_ok(self) -> None:
        result = healthcheck.delay().get()
        self.assertEqual(result, "ok")

    def test_healthcheck_synchronous_call(self) -> None:
        self.assertEqual(healthcheck(), "ok")


class EnqueueValidationTests(SimpleTestCase):
    """Enqueue valideert input voor de task ooit de broker raakt."""

    def setUp(self) -> None:
        # Inject mock renderer zodat happy-path tests werken.
        self._renderer = MagicMock(return_value=("subj", "<p>html</p>", "html", "x@y.nl"))
        MAIL_TYPE_REGISTRY["_test_mail"] = self._renderer
        self.addCleanup(MAIL_TYPE_REGISTRY.pop, "_test_mail", None)

    def test_enqueue_unknown_mail_type_raises(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            enqueue(
                tenant_id=1,
                mail_type="does_not_exist",
                recipient="x@y.nl",
                context_ids={},
                idempotency_key="k1",
            )
        self.assertIn("does_not_exist", str(ctx.exception))

    def test_enqueue_empty_recipient_raises(self) -> None:
        with self.assertRaises(ValueError):
            enqueue(
                tenant_id=1,
                mail_type="_test_mail",
                recipient="",
                context_ids={},
                idempotency_key="k1",
            )

    def test_enqueue_empty_idempotency_key_raises(self) -> None:
        with self.assertRaises(ValueError):
            enqueue(
                tenant_id=1,
                mail_type="_test_mail",
                recipient="x@y.nl",
                context_ids={},
                idempotency_key="",
            )

    @patch("notifications.email_queue.enqueue.send_email_task")
    def test_enqueue_dispatches_with_tenant_id(self, mock_task: MagicMock) -> None:
        enqueue(
            tenant_id=42,
            mail_type="_test_mail",
            recipient="x@y.nl",
            context_ids={"order_id": 7},
            idempotency_key="ready:7:ts",
        )
        mock_task.delay.assert_called_once_with(
            tenant_id=42,
            mail_type="_test_mail",
            recipient="x@y.nl",
            context_ids={"order_id": 7},
            idempotency_key="ready:7:ts",
        )

    @patch("notifications.email_queue.enqueue.send_email_task")
    def test_enqueue_met_countdown_gebruikt_apply_async(self, mock_task: MagicMock) -> None:
        # Een spread-countdown moet via apply_async(countdown=...), niet via delay.
        enqueue(
            tenant_id=1,
            mail_type="_test_mail",
            recipient="x@y.nl",
            context_ids={},
            idempotency_key="k1",
            countdown=2.5,
        )
        mock_task.apply_async.assert_called_once_with(
            kwargs={
                "tenant_id": 1,
                "mail_type": "_test_mail",
                "recipient": "x@y.nl",
                "context_ids": {},
                "idempotency_key": "k1",
            },
            countdown=2.5,
        )
        mock_task.delay.assert_not_called()

    @patch("notifications.email_queue.enqueue.send_email_task")
    def test_enqueue_zonder_countdown_gebruikt_delay(self, mock_task: MagicMock) -> None:
        enqueue(
            tenant_id=1,
            mail_type="_test_mail",
            recipient="x@y.nl",
            context_ids={},
            idempotency_key="k1",
        )
        mock_task.delay.assert_called_once()
        mock_task.apply_async.assert_not_called()


class RetryAfterParserTests(SimpleTestCase):
    """Pluk Mailgun's 'try again after <tijd>' cooldown uit de 420-foutbody."""

    # JSON-dump zoals anymail's describe_response() hem in str(exc) zet.
    _BODY = (
        "Mailgun API response 420 (status code 420):\n"
        '{\n  "message": "Domain mg.korenschoof.example is not allowed to send: '
        'recipient limit exceeded, try again after Sat, 23 May 2026 04:44:48 UTC"\n}'
    )

    def test_parses_exact_mailgun_body(self) -> None:
        now = datetime(2026, 5, 23, 4, 44, 28, tzinfo=UTC)  # 20s ervoor
        self.assertEqual(_parse_retry_after_seconds(self._BODY, now=now), 20.0)

    def test_returns_none_when_phrase_absent(self) -> None:
        self.assertIsNone(_parse_retry_after_seconds("some unrelated 420 error"))

    def test_clamps_past_timestamp_to_zero(self) -> None:
        now = datetime(2026, 5, 23, 5, 0, 0, tzinfo=UTC)  # ruim erna
        self.assertEqual(_parse_retry_after_seconds(self._BODY, now=now), 0.0)

    def test_returns_none_for_naive_timestamp(self) -> None:
        # Zonder timezone is de delta dubbelzinnig -> None (fallback op backoff).
        body = "rate limited, try again after Sat, 23 May 2026 04:44:48"
        self.assertIsNone(_parse_retry_after_seconds(body))


class IdempotencyTests(SimpleTestCase):
    """SETNX-gedrag voor idempotency-key. fakeredis vervangt echte broker-Redis."""

    def setUp(self) -> None:
        self._fake = fakeredis.FakeRedis()
        patcher = patch("notifications.email_queue.tasks.get_redis", return_value=self._fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_idempotency_key_includes_tenant_prefix(self) -> None:
        key = _idempotency_key(tenant_id=42, idempotency_key="ready:7:ts")
        self.assertEqual(key, "emqueue:idemp:42:ready:7:ts")

    def test_first_caller_claims_key(self) -> None:
        ok = _claim_idempotency("emqueue:idemp:1:k", task_id="task-aaa")
        self.assertTrue(ok)
        self.assertEqual(self._fake.get("emqueue:idemp:1:k"), b"pending:task-aaa")

    def test_different_caller_is_blocked(self) -> None:
        _claim_idempotency("emqueue:idemp:1:k", task_id="task-aaa")
        ok = _claim_idempotency("emqueue:idemp:1:k", task_id="task-bbb")
        self.assertFalse(ok)

    def test_self_retry_is_allowed(self) -> None:
        # Zelfde task_id mag de claim opnieuw zien (retry van eigen task).
        _claim_idempotency("emqueue:idemp:1:k", task_id="task-aaa")
        ok = _claim_idempotency("emqueue:idemp:1:k", task_id="task-aaa")
        self.assertTrue(ok)


@override_settings(CELERY_TASK_ALWAYS_EAGER=True, CELERY_TASK_EAGER_PROPAGATES=True)
class SendEmailTaskTests(SimpleTestCase):
    """End-to-end task: idempotency + renderer + msg.send + mark-sent."""

    def setUp(self) -> None:
        self._fake = fakeredis.FakeRedis()
        patcher = patch("notifications.email_queue.tasks.get_redis", return_value=self._fake)
        patcher.start()
        self.addCleanup(patcher.stop)

        # Rate-limit is een aparte concern; bij deze tests altijd granted.
        rate_patcher = patch(
            "notifications.email_queue.tasks.acquire_rate_token", return_value=(True, 0.0)
        )
        rate_patcher.start()
        self.addCleanup(rate_patcher.stop)

        self._renderer = MagicMock(return_value=("subj", "<p>html</p>", "html", "x@y.nl"))
        MAIL_TYPE_REGISTRY["_test_mail"] = self._renderer
        self.addCleanup(MAIL_TYPE_REGISTRY.pop, "_test_mail", None)

    @patch("notifications.email_queue.tasks.Tenant")
    @patch("notifications.email_queue.tasks.EmailMultiAlternatives")
    def test_happy_path_renders_and_sends(self, msg_cls: MagicMock, tenant_cls: MagicMock) -> None:
        msg_instance = msg_cls.return_value
        msg_instance.anymail_status.message_id = "<mailgun-id-1>"
        # SimpleTestCase heeft geen DB: mock Tenant.objects.get om de tenant-
        # lookup voor mailgun-routing te omzeilen.
        tenant_cls.objects.get.return_value = MagicMock(
            mailgun_domain="mg.example.nl", email_provider=""
        )

        send_email_task.apply(
            kwargs={
                "tenant_id": 1,
                "mail_type": "_test_mail",
                "recipient": "to@example.nl",
                "context_ids": {"order_id": 7},
                "idempotency_key": "k1",
            },
            throw=True,
        )

        self._renderer.assert_called_once_with(1, {"order_id": 7})
        msg_cls.assert_called_once()
        msg_instance.send.assert_called_once()
        # Sleutel staat op 'sent:' na afronding.
        stored = self._fake.get("emqueue:idemp:1:k1")
        self.assertEqual(stored, b"sent:<mailgun-id-1>")

    @patch("notifications.email_queue.tasks.Tenant")
    @patch("notifications.email_queue.tasks.EmailMultiAlternatives")
    def test_text_renderer_attaches_nothing(
        self, msg_cls: MagicMock, tenant_cls: MagicMock
    ) -> None:
        """Backwards-compat: een 4-tuple-renderer hangt geen bijlage (tekst-pad puur)."""
        msg_instance = msg_cls.return_value
        msg_instance.anymail_status.message_id = "<id>"
        tenant_cls.objects.get.return_value = MagicMock(
            mailgun_domain="mg.example.nl", email_provider=""
        )

        send_email_task.apply(
            kwargs={
                "tenant_id": 1,
                "mail_type": "_test_mail",
                "recipient": "to@example.nl",
                "context_ids": {},
                "idempotency_key": "k-noattach",
            },
            throw=True,
        )

        msg_instance.attach.assert_not_called()

    @patch("notifications.email_queue.tasks.Tenant")
    @patch("notifications.email_queue.tasks.EmailMultiAlternatives")
    def test_transactional_mail_disables_open_tracking_and_embeds_logo(
        self, msg_cls: MagicMock, tenant_cls: MagicMock
    ) -> None:
        """Queue-mail draagt het logo inline en vraagt Postmark niet om een openpixel."""
        msg_instance = msg_cls.return_value
        msg_instance.anymail_status.message_id = "<id>"
        tenant_cls.objects.get.return_value = MagicMock(
            mailgun_domain="mg.example.nl", email_provider=""
        )
        self._renderer.return_value = (
            "subj",
            f'<html><img src="{MADEFLOW_LOGO_URL}"><p>inhoud</p></html>',
            "inhoud",
            "x@y.nl",
        )

        send_email_task.apply(
            kwargs={
                "tenant_id": 1,
                "mail_type": "_test_mail",
                "recipient": "to@example.nl",
                "context_ids": {},
                "idempotency_key": "k-inline-logo",
            },
            throw=True,
        )

        self.assertFalse(msg_instance.track_opens)
        self.assertFalse(msg_instance.track_clicks)
        html_body = msg_instance.attach_alternative.call_args.args[0]
        inline_logo = msg_instance.attach.call_args.args[0]
        content_id = str(inline_logo["Content-ID"])
        self.assertRegex(content_id, r"^<.+\.email-logo@inline>$")
        self.assertIn(f'src="cid:{content_id[1:-1]}"', html_body)
        self.assertNotIn(MADEFLOW_LOGO_URL, html_body)
        self.assertEqual(inline_logo.get_content_disposition(), "inline")
        self.assertEqual(msg_instance.mixed_subtype, "related")

    @patch("notifications.email_queue.tasks.Tenant")
    @patch("notifications.email_queue.tasks.EmailMultiAlternatives")
    def test_renderer_attachment_is_attached(
        self, msg_cls: MagicMock, tenant_cls: MagicMock
    ) -> None:
        """Een 5-tuple-renderer met bijlage -> precies één msg.attach() met de juiste bytes."""
        msg_instance = msg_cls.return_value
        msg_instance.anymail_status.message_id = "<id>"
        tenant_cls.objects.get.return_value = MagicMock(
            mailgun_domain="mg.example.nl", email_provider=""
        )

        self._renderer.return_value = (
            "subj",
            f'<img src="{MADEFLOW_LOGO_URL}"><p>html</p>',
            "html",
            "x@y.nl",
            ("factuur.pdf", b"%PDF-1.4", "application/pdf"),
        )

        send_email_task.apply(
            kwargs={
                "tenant_id": 1,
                "mail_type": "_test_mail",
                "recipient": "to@example.nl",
                "context_ids": {},
                "idempotency_key": "k-attach",
            },
            throw=True,
        )

        msg_instance.attach.assert_called_once_with("factuur.pdf", b"%PDF-1.4", "application/pdf")
        html_body = msg_instance.attach_alternative.call_args.args[0]
        self.assertIn(MADEFLOW_LOGO_URL, html_body)
        self.assertNotEqual(msg_instance.mixed_subtype, "related")

    @patch("notifications.email_queue.tasks.Tenant")
    @patch("notifications.email_queue.tasks.EmailMultiAlternatives")
    def test_renderer_attachment_none_attaches_nothing(
        self, msg_cls: MagicMock, tenant_cls: MagicMock
    ) -> None:
        """Een 5-tuple met expliciet None als bijlage -> geen attach (compat-pad blijft puur)."""
        msg_instance = msg_cls.return_value
        msg_instance.anymail_status.message_id = "<id>"
        tenant_cls.objects.get.return_value = MagicMock(
            mailgun_domain="mg.example.nl", email_provider=""
        )

        self._renderer.return_value = ("subj", "<p>html</p>", "html", "x@y.nl", None)

        send_email_task.apply(
            kwargs={
                "tenant_id": 1,
                "mail_type": "_test_mail",
                "recipient": "to@example.nl",
                "context_ids": {},
                "idempotency_key": "k-attach-none",
            },
            throw=True,
        )

        msg_instance.attach.assert_not_called()

    @patch("notifications.email_queue.tasks.Tenant")
    @patch("notifications.email_queue.tasks.EmailMultiAlternatives")
    def test_sets_tracking_metadata_for_webhook(
        self, msg_cls: MagicMock, tenant_cls: MagicMock
    ) -> None:
        """C7.0: queue-mail draagt portabele tracking-metadata (tenant/order/type).

        Anymail vertaalt ``msg.metadata`` naar provider-custom-data; bij Mailgun
        komt het terug als user-variables waarop de webhook terugmapt.
        """
        msg_instance = msg_cls.return_value
        msg_instance.anymail_status.message_id = "<id>"
        # email_provider="" -> volg globale default (mailgun in test-settings).
        tenant_cls.objects.get.return_value = MagicMock(
            mailgun_domain="mg.example.nl", sender_domain="", email_provider=""
        )

        send_email_task.apply(
            kwargs={
                "tenant_id": 1,
                "mail_type": "_test_mail",
                "recipient": "to@example.nl",
                "context_ids": {"order_id": 42},
                "idempotency_key": "k-vars",
            },
            throw=True,
        )

        self.assertEqual(msg_instance.metadata["tenant_id"], "1")
        self.assertEqual(msg_instance.metadata["email_type"], "_test_mail")
        self.assertEqual(msg_instance.metadata["order_id"], "42")
        self.assertEqual(msg_instance.tags, ["_test_mail"])

    @patch("notifications.email_queue.tasks.Tenant")
    @patch("notifications.email_queue.tasks.EmailMultiAlternatives")
    def test_sets_invoice_id_in_tracking_metadata(
        self, msg_cls: MagicMock, tenant_cls: MagicMock
    ) -> None:
        """Factuurmail-pad: invoice_id uit context_ids landt in de tracking-metadata."""
        msg_instance = msg_cls.return_value
        msg_instance.anymail_status.message_id = "<id>"
        tenant_cls.objects.get.return_value = MagicMock(
            mailgun_domain="mg.example.nl", sender_domain="", email_provider=""
        )

        send_email_task.apply(
            kwargs={
                "tenant_id": 1,
                "mail_type": "_test_mail",
                "recipient": "to@example.nl",
                "context_ids": {"invoice_id": 55},
                "idempotency_key": "k-inv",
            },
            throw=True,
        )

        self.assertEqual(msg_instance.metadata["invoice_id"], "55")

    @patch("notifications.email_queue.tasks.Tenant")
    @patch("notifications.email_queue.tasks.EmailMultiAlternatives")
    def test_applies_tenant_routing(self, msg_cls: MagicMock, tenant_cls: MagicMock) -> None:
        """Borgt dat de queue-task op het Mailgun-pad esp_extra zet met tenant.mailgun_domain.

        Pre-existing bug (gefixt 2026-05-17): zonder deze routing stuurt
        anymail via globale MAILGUN_SENDER_DOMAIN met DKIM/SPF mismatch en
        phishing-flags bij strikte ontvangers (SimpleLogin, Proton).
        Regressie-vangnet voor toekomstige wijzigingen aan send-pad.
        """
        msg_instance = msg_cls.return_value
        msg_instance.anymail_status.message_id = "<id>"
        # Expliciet email_provider="mailgun": deze test gaat over de Mailgun-tak.
        # Stond hier "" en leunde daarmee op de globale default; toen die na de
        # Postmark-cutover van mailgun naar postmark ging, testte hij stil niets meer.
        tenant_cls.objects.get.return_value = MagicMock(
            mailgun_domain="mg.bakker.nl", sender_domain="", email_provider="mailgun"
        )

        send_email_task.apply(
            kwargs={
                "tenant_id": 42,
                "mail_type": "_test_mail",
                "recipient": "to@example.nl",
                "context_ids": {},
                "idempotency_key": "routing-key",
            },
            throw=True,
        )

        # esp_extra moet gezet zijn met sender_domain van de tenant.
        self.assertEqual(msg_instance.esp_extra, {"sender_domain": "mg.bakker.nl"})

    @patch("notifications.email_queue.tasks.Tenant")
    @patch("notifications.email_queue.tasks.EmailMultiAlternatives")
    def test_postmark_tenant_gets_no_esp_extra(
        self, msg_cls: MagicMock, tenant_cls: MagicMock
    ) -> None:
        """Postmark routeert op het From-domein, dus esp_extra blijft ongemoeid.

        Zou hier wel een Mailgun-sender_domain gezet worden, dan stuurt Anymail
        een veld mee dat Postmark niet kent.
        """
        msg_instance = msg_cls.return_value
        msg_instance.anymail_status.message_id = "<id>"
        tenant_cls.objects.get.return_value = MagicMock(
            mailgun_domain="mg.bakker.nl", sender_domain="mail.bakker.nl", email_provider="postmark"
        )

        send_email_task.apply(
            kwargs={
                "tenant_id": 42,
                "mail_type": "_test_mail",
                "recipient": "to@example.nl",
                "context_ids": {},
                "idempotency_key": "routing-key-postmark",
            },
            throw=True,
        )

        self.assertNotIsInstance(msg_instance.esp_extra, dict)

    @patch("notifications.email_queue.tasks.Tenant")
    @patch("notifications.email_queue.tasks.EmailMultiAlternatives")
    def test_tenant_not_found_falls_back_silently(
        self, msg_cls: MagicMock, tenant_cls: MagicMock
    ) -> None:
        """Tenant verwijderd na enqueue: log + fall-back op globale domain (mail gaat door)."""
        from core.models import Tenant as RealTenant

        msg_instance = msg_cls.return_value
        msg_instance.anymail_status.message_id = "<id>"
        tenant_cls.objects.get.side_effect = RealTenant.DoesNotExist()
        tenant_cls.DoesNotExist = RealTenant.DoesNotExist

        send_email_task.apply(
            kwargs={
                "tenant_id": 999,
                "mail_type": "_test_mail",
                "recipient": "to@example.nl",
                "context_ids": {},
                "idempotency_key": "missing-tenant-key",
            },
            throw=True,
        )

        msg_instance.send.assert_called_once()

    def test_rate_limit_triggers_retry(self) -> None:
        # Vervang de rate-limit mock door één die "blocked" terugkeert.
        with patch(
            "notifications.email_queue.tasks.acquire_rate_token",
            return_value=(False, 0.5),
        ):
            from celery.exceptions import Retry

            with self.assertRaises(Retry):
                send_email_task.apply(
                    kwargs={
                        "tenant_id": 1,
                        "mail_type": "_test_mail",
                        "recipient": "to@example.nl",
                        "context_ids": {},
                        "idempotency_key": "k1",
                    },
                    throw=True,
                )

        # Renderer mag NIET aangeroepen zijn (rate-limit voor renderer).
        self._renderer.assert_not_called()

    def test_mailgun_rate_limit_honors_retry_after_timestamp(self) -> None:
        """420 met 'try again after <tijd>' -> retry op exact dat moment + marge.

        Regressie-vangnet voor de KRS-zaterdag-bug (2026-05-23): bij een batch
        ready-for-pickup mails knalt Mailgun's recipient-burst-limit. Mailgun
        geeft het exacte cooldown-tijdstip; we honoreren dat i.p.v. blind
        exponentieel te gokken en de window te missen.
        """
        from celery.exceptions import Retry

        resp = MagicMock()
        resp.reason = "Unknown"
        resp.json.return_value = {
            "message": (
                "Domain mg.korenschoof.example is not allowed to send: recipient "
                "limit exceeded, try again after Sat, 23 May 2026 04:44:48 UTC"
            )
        }
        exc = AnymailRequestsAPIError("send failed", status_code=420, response=resp)
        exc.status_code = 420  # anymail leidt dit anders af van response (MagicMock)
        fixed_now = datetime(2026, 5, 23, 4, 44, 28, tzinfo=UTC)  # 20s ervoor

        with (
            patch("notifications.email_queue.tasks.EmailMultiAlternatives") as msg_cls,
            patch("notifications.email_queue.tasks.Tenant") as tenant_cls,
            patch("notifications.email_queue.tasks.timezone.now", return_value=fixed_now),
            patch.object(send_email_task, "retry", side_effect=Retry()) as mock_retry,
        ):
            tenant_cls.objects.get.return_value = MagicMock(
                mailgun_domain="mg.korenschoof.example", email_provider=""
            )
            msg_cls.return_value.send.side_effect = exc

            with self.assertRaises(Retry):
                send_email_task.apply(
                    kwargs={
                        "tenant_id": 1,
                        "mail_type": "_test_mail",
                        "recipient": "to@example.nl",
                        "context_ids": {},
                        "idempotency_key": "rl-key",
                    },
                    throw=True,
                )

        mock_retry.assert_called_once()
        # 20s window + 2s klok-skew-marge.
        self.assertAlmostEqual(mock_retry.call_args.kwargs["countdown"], 22.0, places=1)

    @patch("notifications.email_queue.tasks.EmailMultiAlternatives")
    def test_skips_when_other_caller_claimed_key(self, msg_cls: MagicMock) -> None:
        # Andere caller heeft de key al gezet.
        self._fake.set("emqueue:idemp:1:k1", b"pending:other-task")

        send_email_task.apply(
            kwargs={
                "tenant_id": 1,
                "mail_type": "_test_mail",
                "recipient": "to@example.nl",
                "context_ids": {},
                "idempotency_key": "k1",
            },
            throw=True,
        )

        self._renderer.assert_not_called()
        msg_cls.assert_not_called()


class MailQueueRoutingTests(SimpleTestCase):
    """Borgt dat de mail-task naar zijn eigen queue `mail` routeert (COMMIT_3).

    Zonder deze guard kan een verwijderde of foutieve route de mail-task stil
    naar de default-queue laten terugvallen, waar hij weer met backups/Moneybird
    zou concurreren - precies wat de eigen mail-queue moet voorkomen.
    """

    def _route_queue(self, task_name: str) -> str:
        from bakery_backoffice.celery import app

        route = app.amqp.router.route({}, task_name)
        queue = route.get("queue")
        # route() geeft een kombu.Queue terug; we willen de queue-naam.
        return str(getattr(queue, "name", queue))

    def test_mail_task_routeert_naar_mail_queue(self) -> None:
        queue = self._route_queue("notifications.email_queue.send_email_task")
        self.assertEqual(queue, "mail")

    def test_niet_gerouteerde_taak_blijft_op_default_queue(self) -> None:
        # Een willekeurige andere taak valt op de default-queue `celery`.
        queue = self._route_queue("core.tasks.een_andere_taak")
        self.assertEqual(queue, "celery")


class PacingReenqueueTests(SimpleTestCase):
    """Rate-limit pacet (re-enqueue) i.p.v. droppen, zonder failure-budget (COMMIT_4)."""

    _KWARGS = {
        "tenant_id": 1,
        "mail_type": "_test_mail",
        "recipient": "x@y.nl",
        "context_ids": {},
        "idempotency_key": "k1",
    }

    def test_prod_reenqueuet_als_verse_task_zonder_failure_retry(self) -> None:
        from notifications.email_queue.tasks import _reenqueue_for_pacing

        fake_task = MagicMock()
        fake_task.request.is_eager = False
        with patch.object(send_email_task, "apply_async") as mock_async:
            _reenqueue_for_pacing(fake_task, 0.5, dict(self._KWARGS))

        # Verse task (eigen retries=0): Mailgun-8-retry-budget blijft intact.
        mock_async.assert_called_once_with(kwargs=dict(self._KWARGS), countdown=0.5)
        fake_task.retry.assert_not_called()

    def test_eager_valt_terug_op_retry_geen_recursie(self) -> None:
        from celery.exceptions import Retry

        from notifications.email_queue.tasks import _reenqueue_for_pacing

        fake_task = MagicMock()
        fake_task.request.is_eager = True
        fake_task.retry.side_effect = Retry()
        with patch.object(send_email_task, "apply_async") as mock_async:
            with self.assertRaises(Retry):
                _reenqueue_for_pacing(fake_task, 0.5, dict(self._KWARGS))

        fake_task.retry.assert_called_once_with(countdown=0.5, max_retries=None)
        mock_async.assert_not_called()  # geen inline self-re-enqueue in eager
