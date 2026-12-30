"""Tests voor de verleden-datum-guard in `generate_due_order`.

Zonder guard maakt de cron gewoon een order met een afhaaldatum die al voorbij
is, en schuift daarna één stap per beurt bij. Elke oorzaak van achterstand (cron
down, container uit, handmatige data-ingreep) geeft dat gedrag. Deze tests borgen
dat er geen inhaalorder komt, dat de afspraak vooruit wordt gezet, en dat een
afspraak op vandaag zelf gewoon blijft werken.

Klok bevroren via `FrozenTimeMixin` (woensdag 6 mei 2026).
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from accounts.models import CustomerAccount
from core.models.audit_log import ActorType, AuditLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recurring_orders.models import ScheduleOrderLink
from recurring_orders.services import generate_due_order
from recurring_orders.tests_closure_skip import (
    SVC_ENQUEUE,
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)

TODAY = date(2026, 5, 6)


@patch(SVC_ENQUEUE, MagicMock())
class StaleRunDateGuardTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        location = _make_pickup_location(self.tenant)
        self.template_order = _make_template_order(self.tenant, self.customer, product, location)
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )

    def _schedule_at(self, run_date: date):  # type: ignore[no-untyped-def]
        return _make_schedule(self.tenant, self.customer, self.template_order, next_run=run_date)

    def test_run_date_a_week_ago_creates_no_order(self) -> None:
        schedule = self._schedule_at(TODAY - timedelta(days=7))

        self.assertIsNone(generate_due_order(schedule))

        self.assertFalse(ScheduleOrderLink.objects.exists())

    def test_run_date_in_the_past_is_moved_forward(self) -> None:
        schedule = self._schedule_at(TODAY - timedelta(days=7))

        generate_due_order(schedule)

        schedule.refresh_from_db()
        # Wekelijks vanaf 29 april: eerste afhaal vanaf vandaag is 6 mei zelf.
        self.assertEqual(schedule.next_run_date, TODAY)

    def test_long_overdue_schedule_lands_in_the_future_in_one_go(self) -> None:
        # Vier weken achterstand: geen vier inhaalstappen, één sprong.
        schedule = self._schedule_at(TODAY - timedelta(days=28))

        generate_due_order(schedule)

        schedule.refresh_from_db()
        self.assertEqual(schedule.next_run_date, TODAY)

    def test_shift_is_written_to_the_audit_log(self) -> None:
        schedule = self._schedule_at(TODAY - timedelta(days=7))

        generate_due_order(schedule)

        entry = AuditLog.objects.get(action="next_run_date_changed")
        self.assertEqual(entry.actor_type, ActorType.SYSTEM)
        self.assertEqual(entry.field_changes["next_run_date"]["old"], "2026-04-29")
        self.assertEqual(entry.field_changes["next_run_date"]["new"], TODAY.isoformat())

    def test_shift_is_logged_as_its_own_event(self) -> None:
        schedule = self._schedule_at(TODAY - timedelta(days=7))

        with self.assertLogs("recurring_orders.services.generate", level="INFO") as captured:
            generate_due_order(schedule)

        self.assertTrue(
            any("generate_due_order_stale_date_shifted" in line for line in captured.output)
        )

    def test_run_date_today_still_generates(self) -> None:
        schedule = self._schedule_at(TODAY)

        order = generate_due_order(schedule)

        self.assertIsNotNone(order)
        self.assertEqual(order.pickup_date, TODAY)  # type: ignore[union-attr]

    def test_guard_never_deactivates_the_schedule(self) -> None:
        schedule = self._schedule_at(TODAY - timedelta(days=7))

        generate_due_order(schedule)

        schedule.refresh_from_db()
        self.assertTrue(schedule.is_active)
