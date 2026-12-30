"""Ritme- en checkoutstart nemen de taal van de checkout mee (COMMIT_57).

De taal van een vaste bestelling uit de checkout is de taal van de bronorder: de
onveranderlijke keuze van de klant op het moment van afrekenen. Een latere betaaluitkomst
of klik in de mail toetst die niet opnieuw op vrijgave, en een dubbele callback maakt geen
tweede schedule en wijzigt de taal niet.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from django.conf import settings

from orders.models import Order
from recurring_orders.models import OrderSchedule
from recurring_orders.services.checkout_activation import handle_checkout_intent_outcome
from recurring_orders.services.create import create_schedule
from recurring_orders.tests_services_checkout_activation import CheckoutActivationFixture
from recurring_orders.tests_services_checkout_guest_activation import GuestActivationFixture

# Elke plek die een vaste bestelling aanmaakt, met de taalbron. Een nieuwe aanmaker
# zonder classificatie laat de manifesttest falen.
AANMAKERS = {
    "recurring_orders/services/create.py": "create_schedule zelf (taalregel)",
    "recurring_orders/services/mandate.py": "request_mandate geeft taal en vastgelegde taal door",
    "recurring_orders/serializers.py": "klant: servertaal (C56), medewerker: klantvoorkeur",
    "recurring_orders/serializers_mandate.py": "incassostart: servertaal van de klant (C56)",
    "recurring_orders/services/checkout_activation.py": "taal van de bronorder (C57)",
}
_AANROEP = re.compile(r"\b(create_schedule|request_mandate)\(|OrderSchedule\.objects\.create\(")


def _zet_ordertaal(order: Order, taal: str) -> None:
    Order.objects.filter(pk=order.pk).update(language=taal)
    order.refresh_from_db()


class CheckoutStartLanguageTests(CheckoutActivationFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        _zet_ordertaal(self.order, "fr")

    def test_checkout_choice_wins_and_double_callback_keeps_it(self) -> None:
        handle_checkout_intent_outcome(self.order.pk, "paid")
        schedule = OrderSchedule.objects.get(template_order=self.order)
        self.assertEqual(schedule.language, "fr")
        handle_checkout_intent_outcome(self.order.pk, "paid")
        self.assertEqual(OrderSchedule.objects.filter(template_order=self.order).count(), 1)
        schedule.refresh_from_db()
        self.assertEqual(schedule.language, "fr")

    def test_later_outcome_keeps_choice_after_release_is_withdrawn(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        handle_checkout_intent_outcome(self.order.pk, "paid")
        self.assertEqual(OrderSchedule.objects.get(template_order=self.order).language, "fr")

    @patch("recurring_orders.services.mandate.verify_direct_debit_ready", return_value=True)
    def test_direct_debit_start_passes_the_checkout_language(self, _ready: MagicMock) -> None:
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.intent.payment_method = "direct_debit"
        self.intent.save(update_fields=["payment_method", "updated_at"])
        handle_checkout_intent_outcome(self.order.pk, "paid")
        self.assertEqual(OrderSchedule.objects.get(template_order=self.order).language, "fr")

    def test_recorded_language_must_be_supported_and_not_mixed(self) -> None:
        assert self.order.pickup_date is not None
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "template_order": self.order,
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": self.order.pickup_date,
            "created_by_tenant": False,
        }
        extras: list[dict[str, Any]] = [
            {"recorded_language": "es"},
            {"recorded_language": "fr", "language": "en"},
        ]
        for extra in extras:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                create_schedule(**values, **extra)
        self.assertFalse(OrderSchedule.objects.filter(template_order=self.order).exists())


class GuestStartLanguageTests(GuestActivationFixture):
    def test_guest_schedule_keeps_checkout_language_until_the_click(self) -> None:
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        _zet_ordertaal(self.order, "en")
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        handle_checkout_intent_outcome(self.order.pk, "paid")
        schedule = OrderSchedule.objects.get(template_order=self.order)
        self.assertFalse(schedule.is_active)
        self.assertEqual(schedule.language, "en")


class ScheduleCreatorManifestTests(CheckoutActivationFixture):
    def test_every_schedule_creator_is_classified(self) -> None:
        root = Path(settings.BASE_DIR)
        gevonden = set()
        for pad in root.rglob("*.py"):
            relatief = pad.relative_to(root).as_posix()
            if (
                "/migrations/" in relatief
                or "/tests" in relatief
                or Path(relatief).name.startswith("tests")
                or relatief.startswith((".venv", "node_modules", "docs/"))
            ):
                continue
            if _AANROEP.search(pad.read_text(encoding="utf-8", errors="ignore")):
                gevonden.add(relatief)
        self.assertEqual(gevonden, set(AANMAKERS))
