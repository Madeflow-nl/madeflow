"""Automatisch aangemaakt, extra toegevoegd en aangepast in de taal van het event (COMMIT_78C002)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

from django.test import override_settings
from django.utils import translation

from orders.models import Order
from recurring_orders.models import OrderSchedule
from recurring_orders.services import generate_due_order
from recurring_orders.services.extra_in_order import _enqueue_aanpassing
from recurring_orders.services.extra_lines import _enqueue_extra_confirmation
from recurring_orders.tests_closure_skip import SVC_ENQUEUE
from recurring_orders.tests_services_generate_extra import _GenerateExtraBase
from recurring_orders.tests_services_vaste_bestelling_mail import _MailBase


def _talen(enqueue: Any) -> list[str | None]:
    return [
        c.kwargs["communication_context"].language if c.kwargs["communication_context"] else None
        for c in enqueue.call_args_list
    ]


def _sleutels_gelijk(test: Any, enqueue: Any) -> None:
    for c in enqueue.call_args_list:
        test.assertEqual(c.kwargs["communication_context"].event_key, c.kwargs["idempotency_key"])


@override_settings(MAIL_CONTEXT_EMISSION=True)
class GeneratedOrderMailLanguageTests(_GenerateExtraBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.customer.email = "klant@example.com"
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["email", "language_preference"])
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(language="fr")
        self.schedule.refresh_from_db()

    def test_auto_created_mail_follows_the_generated_order_not_the_worker(self) -> None:
        with (
            patch(SVC_ENQUEUE) as enqueue,
            translation.override("nl"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            order = generate_due_order(self.schedule)
        assert order is not None
        self.assertEqual(_talen(enqueue), ["fr"])
        _sleutels_gelijk(self, enqueue)
        context = enqueue.call_args.kwargs["communication_context"]
        self.assertEqual(context.context_ids["order_id"], order.pk)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_sends_the_same_single_mail(self) -> None:
        with patch(SVC_ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            generate_due_order(self.schedule)
        self.assertEqual(_talen(enqueue), [None])


@override_settings(MAIL_CONTEXT_EMISSION=True)
class ExtraAndAdjustedMailLanguageTests(_MailBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(language="de")
        self.schedule.refresh_from_db()
        Order.objects.filter(pk=self.klaar.pk).update(language="fr")
        self.klaar.refresh_from_db()
        self.customer.language_preference = "en"
        self.customer.save(update_fields=["language_preference"])

    def test_extra_added_follows_the_schedule_once_per_quantity(self) -> None:
        extra = cast(Any, SimpleNamespace(pk=7, quantity=2))
        with (
            patch("recurring_orders.services.extra_lines.enqueue") as enqueue,
            translation.override("nl"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            _enqueue_extra_confirmation(self.schedule, extra)
            _enqueue_extra_confirmation(self.schedule, extra)
        self.assertEqual(_talen(enqueue), ["de", "de"])
        _sleutels_gelijk(self, enqueue)
        contexten = {c.kwargs["communication_context"].pk for c in enqueue.call_args_list}
        self.assertEqual(len(contexten), 1)

    def test_adjusted_mail_follows_the_order_not_the_staff_member(self) -> None:
        with (
            patch("notifications.email_queue.enqueue.enqueue") as enqueue,
            translation.override("en"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            _enqueue_aanpassing(self.schedule, self.klaar, self.brood, 1, "erbij", "x1")
        self.assertEqual(_talen(enqueue), ["fr"])
        _sleutels_gelijk(self, enqueue)
