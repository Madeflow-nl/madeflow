"""Vaste-bestellingmails dragen de vaste context van hun event (COMMIT_78).

Gastactivatie volgt de bronorder, ook bij een latere klik of herinnering; de wijzigmail
volgt de vaste bestelling zelf, niet wie hem wijzigt. Het manifest onderaan noemt elke
mailsoort in `recurring_orders` met zijn status, zodat geen soort stil als gedekt telt.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from unittest.mock import patch

from django.core import mail
from django.test import SimpleTestCase, override_settings

from notifications.tests_guest_activation_mails import GuestMailFixture
from orders.models import Order
from payments.models import DirectDebitMandate
from recurring_orders.models import OrderSchedule
from recurring_orders.services.create import (
    _enqueue_pause_confirmation,
    _enqueue_schedule_stopped,
)
from recurring_orders.services.guest_activation_mail import (
    MAIL_DONE,
    MAIL_REMINDER,
    enqueue_guest_activation_mail,
)
from recurring_orders.services.mandate import (
    _mail_tenant_mandate_confirmed,
    send_mandate_confirmed_mail,
    send_mandate_invite_mail,
)
from recurring_orders.services.mandate_switch import send_mandate_ended_mail
from recurring_orders.tests_services_vaste_bestelling_mail import _MailBase

_GAST_ENQUEUE = "recurring_orders.services.guest_activation_mail.enqueue"

# Elke mailsoort die `recurring_orders` in de queue zet, met waar zijn taal geregeld is.
MANIFEST = {
    "recurring_activation_reminder": "C78",
    "recurring_activation_done": "C78",
    "recurring_activation_not_started": "C78",
    "recurring_schedule_changed": "C78",
    "recurring_schedule_created": "C78C001",
    "recurring_schedule_stopped": "C78C001",
    "auto_recurring_paused": "C78C001",
    "recurring_extra_added": "C78C002",
    "recurring_order_cancelled_by_closure": "C78C003",
    "auto_recurring_order_created": "C78C002",
    "recurring_mandate_request": "C78C001",
    "recurring_mandate_confirmed": "C78C001",
    "recurring_mandate_expired": "C78C001",
    "recurring_mandate_withdrawn": "C78C001",
    "recurring_niet_ingepland_bakker": "C78C003",
    "recurring_order_adjusted": "C78C002",
    "recurring_closure_shifted": "C78C003",
    "recurring_start_mislukt_bakker": "C78C004",
    "tenant_vacation_skip_notice": "C78C004",
    # Samenvoegmail (PLAN_LEVERING_ANDERE_DAG COMMIT_8): context_voor_queue met order en schedule.
    "recurring_levering_samengevoegd": "LAD08",
    # Directe mail aan de bakker (send_email met email_type).
    "baker_mandate_confirmed": "C78C001",
}


def _taal(enqueue: Any) -> list[str | None]:
    return [
        c.kwargs["communication_context"].language if c.kwargs["communication_context"] else None
        for c in enqueue.call_args_list
    ]


@override_settings(MAIL_CONTEXT_EMISSION=True)
class GuestActivationMailLanguageTests(GuestMailFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        Order.objects.filter(pk=self.intent.source_order_id).update(language="fr")
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        self.intent.refresh_from_db()

    def test_later_activation_mails_keep_the_source_order_language(self) -> None:
        with patch(_GAST_ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            enqueue_guest_activation_mail(self.intent, MAIL_REMINDER)
            enqueue_guest_activation_mail(self.intent, MAIL_DONE)
        self.assertEqual(_taal(enqueue), ["fr", "fr"])
        sleutels = [c.kwargs["idempotency_key"] for c in enqueue.call_args_list]
        contexten = [c.kwargs["communication_context"].event_key for c in enqueue.call_args_list]
        self.assertEqual(sleutels, contexten)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_sends_exactly_one_old_mail(self) -> None:
        with patch(_GAST_ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            enqueue_guest_activation_mail(self.intent, MAIL_DONE)
        self.assertEqual(_taal(enqueue), [None])


@override_settings(MAIL_CONTEXT_EMISSION=True)
class ScheduleChangedMailLanguageTests(_MailBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(language="de")
        self.schedule.refresh_from_db()
        self.staff.language_preference = "en"
        self.staff.save(update_fields=["language_preference"])

    def test_change_mail_follows_schedule_not_the_editor(self) -> None:
        _uitkomst, enqueue = self._wijzig(
            mail=True, regels=[{"product_id": self.brood.pk, "quantity": 3}]
        )
        self.assertEqual(_taal(enqueue), ["de"])
        context = enqueue.call_args.kwargs["communication_context"]
        self.assertEqual(context.event_key, enqueue.call_args.kwargs["idempotency_key"])
        self.assertEqual(context.context_ids["schedule_id"], self.schedule.pk)


@override_settings(MAIL_CONTEXT_EMISSION=True)
class ScheduleAndMandateMailLanguageTests(_MailBase):
    """COMMIT_78C001: vaste bestelling en machtiging volgen de taal van de afspraak."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "nl"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(language="de")
        self.schedule.refresh_from_db()
        self.customer.language_preference = "fr"
        self.customer.save(update_fields=["language_preference"])
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            status=DirectDebitMandate.STATUS_PENDING,
        )

    def test_schedule_mails_follow_the_schedule_with_existing_keys(self) -> None:
        from datetime import date

        with (
            patch("recurring_orders.services.create.enqueue") as enqueue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            _enqueue_schedule_stopped(self.schedule)
            _enqueue_pause_confirmation(self.schedule, date(2026, 12, 1), "recurring-paused:x")
        self.assertEqual(_taal(enqueue), ["de", "de"])
        for call in enqueue.call_args_list:
            self.assertEqual(
                call.kwargs["communication_context"].event_key, call.kwargs["idempotency_key"]
            )

    def test_mandate_mails_follow_the_schedule_of_the_mandate(self) -> None:
        with (
            patch("recurring_orders.services.mandate.enqueue") as enqueue,
            patch("recurring_orders.services.mandate_switch.enqueue") as einde,
            self.captureOnCommitCallbacks(execute=True),
        ):
            send_mandate_invite_mail(self.mandate)
            send_mandate_confirmed_mail(self.mandate)
            send_mandate_ended_mail(self.mandate, vervallen=True)
        self.assertEqual(_taal(enqueue) + _taal(einde), ["de", "de", "de"])
        self.assertEqual(
            einde.call_args.kwargs["communication_context"].event_key,
            f"recurring_mandate_expired:{self.mandate.pk}",
        )

    def test_baker_mail_goes_to_shared_mailbox_in_tenant_default(self) -> None:
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.default_language = "en"
        self.tenant.save(update_fields=["notification_email", "default_language"])
        self.mandate.tenant.refresh_from_db()
        _mail_tenant_mandate_confirmed(self.mandate)
        from notifications.communication_models import CommunicationContext

        context = CommunicationContext.objects.get(recipient="bakker@example.com")
        self.assertEqual(
            (context.language, context.event_key),
            ("en", f"baker-mandate-confirmed:{self.mandate.pk}"),
        )
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_sends_exactly_the_old_mail(self) -> None:
        with (
            patch("recurring_orders.services.create.enqueue") as enqueue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            _enqueue_schedule_stopped(self.schedule)
        self.assertEqual(_taal(enqueue), [None])
        self.assertEqual(enqueue.call_count, 1)


class RecurringMailManifestTests(SimpleTestCase):
    def test_every_recurring_mail_type_is_in_the_manifest(self) -> None:
        bron = Path(__file__).resolve().parent
        gevonden: set[str] = set()
        for pad in bron.rglob("*.py"):
            if pad.name.startswith("tests") or "migrations" in pad.parts:
                continue
            tekst = pad.read_text()
            gevonden |= set(re.findall(r'mail_type="([a-z_]+)"', tekst))  # ook email_type=
            gevonden |= set(re.findall(r'^MAIL_TYPE = "([a-z_]+)"', tekst, re.MULTILINE))
            gevonden |= set(re.findall(r'"(recurring_mandate_(?:expired|withdrawn))"', tekst))
            if 'mail_type=f"recurring_activation_{kind}"' in tekst:
                gevonden |= {
                    f"recurring_activation_{k}" for k in ("reminder", "done", "not_started")
                }
        self.assertEqual(gevonden, set(MANIFEST))
