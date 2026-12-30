"""Tests voor het terminale-fout-vangnet van de mail-task (COMMIT_2).

De regel die elke test uitspreekt: een queue-mail die terminaal faalt verdwijnt
nooit geruisloos - hij landt in de dead-letter + een stil alarm, exception-
agnostisch (ConnectionError, renderer-fout, MaxRetriesExceeded, MailgunPermanent),
idempotent bij een tweede fout, en bij succes gebeurt er niets.

Twee tests gaan door het echte uitvoerpad (`apply()` roept `on_failure` aan),
de overige roepen `on_failure` direct aan met een geconstrueerde fout - dat is
exact hoe Celery de handler aanroept, maar zonder de retry-machinerie te tergen.
"""

from __future__ import annotations

from typing import cast
from unittest.mock import MagicMock, patch

import fakeredis
import redis
from celery.exceptions import MaxRetriesExceededError
from django.db.models import QuerySet
from django.test import override_settings

from alerts.models import Alert
from alerts.services import AlertService
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from notifications.email_queue.alerts import send_dead_letter_threshold_alert
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY, send_email_task
from notifications.exceptions import MailgunPermanent
from notifications.models import FailedOutboundEmail


class MailDeadLetterVangnetTests(FrozenTimeMixin, MadeFlowTestCase):
    def _mail_kwargs(self, **overrides: object) -> dict[str, object]:
        base: dict[str, object] = {
            "tenant_id": self.tenant.pk,
            "mail_type": "ready_for_pickup",
            "recipient": "klant@example.nl",
            "context_ids": {"order_id": 7},
            "idempotency_key": "ready-for-pickup:7",
        }
        base.update(overrides)
        return base

    def _dead_letters(self) -> QuerySet[FailedOutboundEmail]:
        # for_tenant() is getypeerd als Any; cast terug naar de concrete QuerySet.
        return cast(
            "QuerySet[FailedOutboundEmail]", FailedOutboundEmail.objects.for_tenant(self.tenant)
        )

    def _open_alarms(self) -> QuerySet[Alert]:
        return Alert.objects.filter(
            tenant=self.tenant, alert_type="mail_dead_letter", is_read=False
        )

    # --- echte-pad-wiring: apply() roept on_failure aan -----------------------

    def test_connection_error_bij_acquire_belandt_in_dead_letter(self) -> None:
        # Redis valt om bij de rate-limit-acquire (vóór de idempotency-claim).
        with patch(
            "notifications.email_queue.tasks.acquire_rate_token",
            side_effect=redis.ConnectionError("redis down"),
        ):
            send_email_task.apply(kwargs=self._mail_kwargs(idempotency_key="conn-1"), throw=False)

        self.assertEqual(self._dead_letters().count(), 1)
        row = self._dead_letters().get()
        self.assertEqual(row.recipient, "klant@example.nl")
        self.assertIn("ConnectionError", row.failure_reason)
        self.assertEqual(self._open_alarms().count(), 1)

    def test_renderer_fout_belandt_in_dead_letter(self) -> None:
        def _boom(tenant_id: int, context_ids: dict[str, int]) -> tuple[str, str, str, str]:
            raise KeyError("order_id")

        MAIL_TYPE_REGISTRY["_vangnet_boom"] = _boom
        self.addCleanup(MAIL_TYPE_REGISTRY.pop, "_vangnet_boom", None)
        fake = fakeredis.FakeRedis()

        with (
            patch("notifications.email_queue.tasks.get_redis", return_value=fake),
            patch("notifications.email_queue.tasks.acquire_rate_token", return_value=(True, 0.0)),
        ):
            send_email_task.apply(
                kwargs=self._mail_kwargs(mail_type="_vangnet_boom", idempotency_key="boom-1"),
                throw=False,
            )

        self.assertEqual(self._dead_letters().count(), 1)
        self.assertIn("KeyError", self._dead_letters().get().failure_reason)
        self.assertEqual(self._open_alarms().count(), 1)

    # --- directe on_failure-aanroep per fouttype ------------------------------

    def test_max_retries_exceeded_belandt_in_dead_letter(self) -> None:
        send_email_task.on_failure(
            MaxRetriesExceededError("uitgeput"),
            task_id="t-mr",
            args=(),
            kwargs=self._mail_kwargs(idempotency_key="mr-1"),
            einfo=None,
        )
        self.assertEqual(self._dead_letters().count(), 1)
        self.assertEqual(self._open_alarms().count(), 1)

    def test_mailgun_permanent_belandt_in_dead_letter(self) -> None:
        send_email_task.on_failure(
            MailgunPermanent("400 permanent fail"),
            task_id="t-mp",
            args=(),
            kwargs=self._mail_kwargs(idempotency_key="mp-1"),
            einfo=None,
        )
        self.assertEqual(self._dead_letters().count(), 1)
        self.assertEqual(self._open_alarms().count(), 1)

    # --- idempotent + dedup ---------------------------------------------------

    def test_zelfde_mail_faalt_tweemaal_geeft_een_rij_en_een_alarm(self) -> None:
        kwargs = self._mail_kwargs(idempotency_key="dup-1")
        send_email_task.on_failure(
            MaxRetriesExceededError(), task_id="t-a", args=(), kwargs=kwargs, einfo=None
        )
        send_email_task.on_failure(
            MaxRetriesExceededError(), task_id="t-b", args=(), kwargs=kwargs, einfo=None
        )
        self.assertEqual(self._dead_letters().count(), 1)
        self.assertEqual(self._open_alarms().count(), 1)

    def test_alarm_sluit_bij_nul_onopgelost(self) -> None:
        AlertService.create_or_update_mail_dead_letter_alert(self.tenant, count=2)
        self.assertEqual(self._open_alarms().count(), 1)
        AlertService.create_or_update_mail_dead_letter_alert(self.tenant, count=0)
        self.assertEqual(self._open_alarms().count(), 0)

    # --- happy: succes laat geen spoor na -------------------------------------

    def test_succesvolle_mail_geen_dead_letter_geen_alarm(self) -> None:
        renderer = MagicMock(return_value=("subj", "<p>html</p>", "html", "x@y.nl"))
        MAIL_TYPE_REGISTRY["_vangnet_ok"] = renderer
        self.addCleanup(MAIL_TYPE_REGISTRY.pop, "_vangnet_ok", None)
        fake = fakeredis.FakeRedis()

        with (
            patch("notifications.email_queue.tasks.get_redis", return_value=fake),
            patch("notifications.email_queue.tasks.acquire_rate_token", return_value=(True, 0.0)),
            patch("notifications.email_queue.tasks.EmailMultiAlternatives") as msg_cls,
            patch("notifications.email_queue.tasks.Tenant") as tenant_cls,
        ):
            msg_cls.return_value.anymail_status.message_id = "<id>"
            tenant_cls.objects.get.return_value = MagicMock(
                mailgun_domain="mg.example.nl", email_provider=""
            )
            send_email_task.apply(
                kwargs=self._mail_kwargs(mail_type="_vangnet_ok", idempotency_key="ok-1"),
                throw=True,
            )

        self.assertEqual(self._dead_letters().count(), 0)
        self.assertEqual(self._open_alarms().count(), 0)


class MailDeadLetterThresholdTests(FrozenTimeMixin, MadeFlowTestCase):
    """Boven de drempel = directe (gethrottlede) melding; eronder stil (COMMIT_6)."""

    def _kwargs(self, **over: object) -> dict[str, object]:
        base: dict[str, object] = {
            "tenant_id": self.tenant.pk,
            "mail_type": "ready_for_pickup",
            "recipient": "klant@example.nl",
            "context_ids": {},
            "idempotency_key": "dl",
        }
        base.update(over)
        return base

    @override_settings(MAIL_DEAD_LETTER_ALERT_THRESHOLD=2)
    def test_op_drempel_stuurt_directe_melding(self) -> None:
        FailedOutboundEmail.objects.create(
            tenant=self.tenant,
            mail_type="ready_for_pickup",
            recipient="a@example.nl",
            context_ids={},
            idempotency_key="pre",
            failure_reason="x",
        )
        with patch(
            "notifications.email_queue.alerts.send_dead_letter_threshold_alert"
        ) as mock_alert:
            send_email_task.on_failure(
                MaxRetriesExceededError(),
                task_id="t",
                args=(),
                kwargs=self._kwargs(idempotency_key="dl-2"),
                einfo=None,
            )
        mock_alert.assert_called_once_with(self.tenant.pk, 2)

    @override_settings(MAIL_DEAD_LETTER_ALERT_THRESHOLD=5)
    def test_onder_drempel_geen_directe_melding(self) -> None:
        with patch(
            "notifications.email_queue.alerts.send_dead_letter_threshold_alert"
        ) as mock_alert:
            send_email_task.on_failure(
                MaxRetriesExceededError(),
                task_id="t",
                args=(),
                kwargs=self._kwargs(idempotency_key="dl-1"),
                einfo=None,
            )
        mock_alert.assert_not_called()

    def test_directe_melding_gethrottled_per_tenant(self) -> None:
        fake = fakeredis.FakeRedis()
        with (
            patch("notifications.email_queue.alerts.get_redis", return_value=fake),
            override_settings(LANDING_NOTIFY_EMAIL="ops@madeflow.nl"),
            patch("notifications.services.send_email", return_value=True) as mock_send,
        ):
            first = send_dead_letter_threshold_alert(self.tenant.pk, 10)
            second = send_dead_letter_threshold_alert(self.tenant.pk, 11)
        self.assertTrue(first)
        self.assertFalse(second)  # 1u throttle: tweede binnen het venster valt weg
        mock_send.assert_called_once()
