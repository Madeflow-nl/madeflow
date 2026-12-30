"""Start-mislukt- en vakantie-overslagmail aan de bakker in de tenantstandaard (COMMIT_78C004)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from django.test import override_settings
from django.utils import translation

from orders.models import Order
from recurring_orders.management.commands.generate_recurring_orders import (
    _notify_tenant_closure_skip,
)
from recurring_orders.services.checkout_activation import _wijs_af_zonder_haalbare_start
from recurring_orders.tests_services_checkout_activation import CheckoutActivationFixture

_ENQUEUE = "notifications.email_queue.enqueue.enqueue"
_CMD_ENQUEUE = "recurring_orders.management.commands.generate_recurring_orders.enqueue"


def _talen(enqueue: Any) -> list[str | None]:
    return [
        c.kwargs["communication_context"].language if c.kwargs["communication_context"] else None
        for c in enqueue.call_args_list
    ]


@override_settings(MAIL_CONTEXT_EMISSION=True)
class StartAndVacationMailLanguageTests(CheckoutActivationFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "de"
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save(update_fields=["language_pack", "default_language", "notification_email"])
        Order.objects.filter(pk=self.order.pk).update(language="fr")

    def test_start_failed_baker_mail_uses_tenant_default_not_order(self) -> None:
        with (
            patch(_ENQUEUE) as enqueue,
            translation.override("en"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            _wijs_af_zonder_haalbare_start(self.intent, reden="tijdelijk")
        self.assertEqual(_talen(enqueue), ["de"])
        context = enqueue.call_args.kwargs["communication_context"]
        self.assertEqual(context.event_key, f"start-mislukt-bakker:{self.intent.pk}")

    def test_vacation_skip_notice_uses_tenant_default_and_repeats_same_context(self) -> None:
        skips: Any = [(SimpleNamespace(id=5), date(2026, 12, 24), "Kerst", date(2026, 12, 23))]
        with patch(_CMD_ENQUEUE) as enqueue, translation.override("fr"):
            _notify_tenant_closure_skip(self.tenant, skips)
            _notify_tenant_closure_skip(self.tenant, skips)
        self.assertEqual(_talen(enqueue), ["de", "de"])
        contexten = {c.kwargs["communication_context"].pk for c in enqueue.call_args_list}
        self.assertEqual(len(contexten), 1)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_sends_without_context(self) -> None:
        skips: Any = [(SimpleNamespace(id=5), date(2026, 12, 24), "Kerst", None)]
        with patch(_CMD_ENQUEUE) as enqueue:
            _notify_tenant_closure_skip(self.tenant, skips)
        self.assertEqual(_talen(enqueue), [None])
