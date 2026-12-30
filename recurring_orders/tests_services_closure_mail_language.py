"""Sluitingsmails en bakkermelding in de taal van hun event (COMMIT_78C003)."""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest.mock import patch

from django.test import override_settings
from django.utils import translation

from orders.models import Order
from recurring_orders.models import OrderSchedule
from recurring_orders.services.closure_cancel import CancelledSchedule, _mail_customer_for_schedule
from recurring_orders.services.closure_shift import _notify_customer_of_shift
from recurring_orders.services.generate_uitzondering import meld_niet_ingepland_aan_bakker
from recurring_orders.tests_services_vaste_bestelling_mail import _MailBase

_UITZONDERING_ENQUEUE = "notifications.email_queue.enqueue.enqueue"


def _talen(enqueue: Any) -> list[str | None]:
    return [
        c.kwargs["communication_context"].language if c.kwargs["communication_context"] else None
        for c in enqueue.call_args_list
    ]


@override_settings(MAIL_CONTEXT_EMISSION=True)
class ClosureMailLanguageTests(_MailBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "en"
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save(update_fields=["language_pack", "default_language", "notification_email"])
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(language="de")
        self.schedule.refresh_from_db()
        Order.objects.filter(pk=self.klaar.pk).update(language="fr")
        self.klaar.refresh_from_db()
        self.customer.language_preference = "fr"
        self.customer.save(update_fields=["language_preference"])

    def test_cancelled_by_closure_follows_schedule_one_context_per_date(self) -> None:
        item = CancelledSchedule(
            schedule_id=self.schedule.pk,
            customer_name="Klant",
            dates=[date(2026, 12, 24), date(2026, 12, 31)],
        )
        with (
            patch("notifications.email_queue.enqueue.enqueue") as enqueue,
            translation.override("nl"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            _mail_customer_for_schedule(self.tenant, item)
        self.assertEqual(_talen(enqueue), ["de", "de"])
        for c in enqueue.call_args_list:
            self.assertEqual(
                c.kwargs["communication_context"].event_key, c.kwargs["idempotency_key"]
            )

    def test_shift_follows_schedule_and_repeat_reuses_context(self) -> None:
        with patch("recurring_orders.services.closure_shift.enqueue") as enqueue:
            for _ in range(2):
                _notify_customer_of_shift(self.schedule, date(2026, 12, 24), date(2026, 12, 23))
        self.assertEqual(_talen(enqueue), ["de", "de"])
        contexten = {c.kwargs["communication_context"].pk for c in enqueue.call_args_list}
        self.assertEqual(len(contexten), 1)

    def test_baker_notice_uses_tenant_default_never_order_language(self) -> None:
        with (
            patch(_UITZONDERING_ENQUEUE) as enqueue,
            translation.override("fr"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            meld_niet_ingepland_aan_bakker(self.klaar)
        self.assertEqual(_talen(enqueue), ["en"])
        self.assertEqual(enqueue.call_args.kwargs["recipient"], "bakker@example.com")

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_sends_the_same_mail_without_context(self) -> None:
        with patch("recurring_orders.services.closure_shift.enqueue") as enqueue:
            _notify_customer_of_shift(self.schedule, date(2026, 12, 24), date(2026, 12, 23))
        self.assertEqual(_talen(enqueue), [None])
