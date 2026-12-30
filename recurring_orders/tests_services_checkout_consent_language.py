"""Checkoutintentie, machtiging en activatie delen één toestemmingsbewijs (COMMIT_61).

Een vertraagde activatie na een taalwissel van de klant, een dubbele callback of een
wijziging aan de bronorder levert hetzelfde bewijs en één activatie op. Het bewijs wordt
nooit opnieuw opgebouwd in de taal van een later scherm. Mollie is overal gemockt.
"""

from __future__ import annotations

import copy
from typing import Any
from unittest.mock import patch

from django.utils import translation

from payments.models import DirectDebitMandate, Payment
from recurring_orders.models import INTENT_STATUS_ACTIVATED, OrderSchedule, RecurringCheckoutIntent
from recurring_orders.services.checkout_activation import handle_checkout_intent_outcome
from recurring_orders.services.checkout_intent import save_checkout_intent
from recurring_orders.tests_services_checkout_activation import CheckoutActivationFixture
from recurring_orders.tests_services_mandate_confirm import (
    _PAYMENT_SERVICE,
    MandateConfirmTestBase,
)

BEWIJS: dict[str, Any] = {
    "versie": "2026-09-13",
    "tekst": "Ik geef Testbakkerij toestemming om maandelijks automatisch af te schrijven.",
    "tekst_taal": "nl",
    "taal": "fr",
    "gegeven_op": "2026-09-13T10:00:00+02:00",
    "bedrag": "9.00",
    "regels": [{"aantal": 1, "naam": "Pain aux céréales"}],
    "ritme": {"frequentie": "biweekly", "weekdagen": [], "interval_dagen": None},
}


class CheckoutConsentChainTests(CheckoutActivationFixture):
    def setUp(self) -> None:
        super().setUp()
        self.order.language = "fr"
        self.order.save(update_fields=["language"])
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            consent_snapshot=BEWIJS, consent_ip="203.0.113.9"
        )
        self.intent.refresh_from_db()

    def bewijs(self) -> tuple[dict[str, Any], str | None]:
        self.intent.refresh_from_db()
        return self.intent.consent_snapshot, self.intent.consent_ip

    def test_delayed_activation_after_language_change_keeps_evidence(self) -> None:
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        with translation.override("de"):
            handle_checkout_intent_outcome(self.order.pk, "paid")
        self.assertEqual(self.bewijs(), (BEWIJS, "203.0.113.9"))
        schedule = self.intent.activated_schedule
        assert schedule is not None
        self.assertEqual((self.intent.status, schedule.language), (INTENT_STATUS_ACTIVATED, "fr"))

    def test_double_callback_and_source_edit_give_one_activation_same_evidence(self) -> None:
        handle_checkout_intent_outcome(self.order.pk, "paid")
        self.order.lines.update(line_description="Andere tekst")
        self.order.language = "de"
        self.order.save(update_fields=["language"])
        handle_checkout_intent_outcome(self.order.pk, "paid")
        self.assertEqual(OrderSchedule.objects.filter(template_order=self.order).count(), 1)
        self.assertEqual(self.bewijs(), (BEWIJS, "203.0.113.9"))

    def test_evidence_is_immutable_and_replay_keeps_the_first(self) -> None:
        self.intent.consent_snapshot = {**BEWIJS, "taal": "de"}
        with self.assertRaises(ValueError):
            self.intent.save()
        self.intent.refresh_from_db()
        self.intent.save(update_fields=["updated_at"])  # andere velden blijven opslaanbaar
        replay = save_checkout_intent(
            tenant=self.tenant,
            source_order=self.order,
            frequency=self.intent.frequency,
            weekday_mask=list(self.intent.weekday_mask),
            interval_days=self.intent.interval_days,
            start_date=self.intent.start_date,
            actor_user=self.user,
            consent_snapshot={**BEWIJS, "taal": "de"},
            consent_ip="198.51.100.1",
        )
        self.assertEqual(replay.pk, self.intent.pk)
        self.assertEqual(self.bewijs(), (BEWIJS, "203.0.113.9"))


class CheckoutMandateConfirmTests(MandateConfirmTestBase):
    """Een machtiging uit de checkout houdt het checkoutbewijs, ook via de bevestigroute."""

    def test_confirm_never_rebuilds_checkout_evidence_in_screen_language(self) -> None:
        bron = self.schedule.template_order
        assert bron is not None
        RecurringCheckoutIntent.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            source_order=bron,
            frequency="weekly",
            weekday_mask=[],
            start_date=self.schedule.start_date,
            consent_snapshot=BEWIJS,
            consent_ip="203.0.113.9",
        )
        betaling = Payment.objects.create(order=bron, amount=bron.total, status="paid")
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(
            first_payment=betaling,
            confirmation_snapshot=copy.deepcopy(BEWIJS),
            confirmed_ip="203.0.113.9",
        )
        self.mandate.refresh_from_db()
        with patch(_PAYMENT_SERVICE) as mock_service, translation.override("de"):
            service = self._mock_payment_service(mock_service)
            self._confirm(service)
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.confirmation_snapshot, BEWIJS)
        self.assertEqual(self.mandate.confirmed_ip, "203.0.113.9")

    def test_ordinary_mandate_still_records_confirmation_evidence(self) -> None:
        with patch(_PAYMENT_SERVICE) as mock_service:
            service = self._mock_payment_service(mock_service)
            self._confirm(service)
        self.mandate.refresh_from_db()
        self.assertIn("eerste_afhaaldag", self.mandate.confirmation_snapshot)
