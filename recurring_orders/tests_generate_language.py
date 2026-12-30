"""De generator gebruikt de vastgelegde taal van de vaste bestelling (COMMIT_58).

Een Franse afspraak levert een Franse bestelling op, ook als de worker in het Nederlands
draait, de vrijgave intussen is ingetrokken of de cron twee keer loopt. Een volgende run in
een andere taal raakt de eerder gemaakte bestelling niet.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import translation

from orders.models import Order
from orders.models.language_snapshot import SNAPSHOT_RECORDED
from orders.services.order_create import create_order
from recurring_orders.models import OrderSchedule
from recurring_orders.services import generate_due_order
from recurring_orders.tests_closure_skip import SVC_ENQUEUE
from recurring_orders.tests_services_generate_extra import RUN_DATE, _GenerateExtraBase
from recurring_orders.tests_services_mandate_confirm import (
    _PAYMENT_SERVICE,
    MandateConfirmTestBase,
)


@patch(SVC_ENQUEUE, MagicMock())
class GenerateLanguageTests(_GenerateExtraBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(language="fr")
        self.schedule.refresh_from_db()

    def test_french_schedule_generated_by_dutch_worker_is_french(self) -> None:
        with translation.override("nl"):
            order = generate_due_order(self.schedule)
        assert order is not None
        self.assertEqual(order.language, "fr")
        line = order.lines.get()
        self.assertEqual(line.text_snapshot_status, SNAPSHOT_RECORDED)

    def test_withdrawn_release_and_double_cron_keep_one_french_order(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        first = generate_due_order(self.schedule)
        self.schedule.next_run_date = RUN_DATE
        self.schedule.save(update_fields=["next_run_date"])
        second = generate_due_order(self.schedule)
        assert first is not None
        self.assertEqual(first.language, "fr")
        self.assertTrue(second is None or second.pk == first.pk)
        self.assertEqual(
            Order.objects.filter(
                tenant=self.tenant, created_via=first.created_via, pickup_date=RUN_DATE
            ).count(),
            1,
        )

    def test_next_run_in_german_leaves_the_earlier_french_order(self) -> None:
        first = generate_due_order(self.schedule)
        assert first is not None
        self.schedule.refresh_from_db()
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(language="de")
        self.schedule.refresh_from_db()
        self.assertGreater(self.schedule.next_run_date, RUN_DATE)
        second = generate_due_order(self.schedule)
        assert second is not None
        self.assertEqual(second.language, "de")
        first.refresh_from_db()
        self.assertEqual(first.language, "fr")

    def test_recorded_language_must_be_supported_and_not_mixed(self) -> None:
        extras: list[dict[str, Any]] = [
            {"recorded_language": "es"},
            {"recorded_language": "fr", "language": "en"},
        ]
        for extra in extras:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                create_order(
                    customer=self.customer,
                    lines=[],
                    payment_method="on_account",
                    tenant=self.tenant,
                    fulfilment_type="pickup",
                    **extra,
                )


class FirstDirectDebitOrderLanguageTests(MandateConfirmTestBase):
    def test_first_direct_debit_order_uses_the_schedule_language(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(language="fr")
        self.mandate.refresh_from_db()
        with patch(_PAYMENT_SERVICE) as mock_service, translation.override("nl"):
            service = self._mock_payment_service(mock_service)
            result = self._confirm(service)
        order = result.order  # type: ignore[attr-defined]
        assert order is not None
        self.assertEqual(order.language, "fr")
