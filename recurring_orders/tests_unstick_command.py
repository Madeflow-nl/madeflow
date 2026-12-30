"""Tests voor `unstick_recurring_schedules`: herstel met een mens aan de knop.

De droogloop is de default en wijzigt niets; schrijven vereist `--apply`. Anders
dan het cron-pad loopt het herstel WEL door `update_next_run_date`, met open-dag-,
capaciteits- en audit-controle: hier is een geweigerde datum juist informatie.

Klok bevroren via `FrozenTimeMixin` (woensdag 6 mei 2026).
"""

from __future__ import annotations

from datetime import date, timedelta
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import CommandError, call_command

from core.models.audit_log import AuditLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from recurring_orders.models import OrderSchedule
from recurring_orders.tests_closure_skip import (
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)

TODAY = date(2026, 5, 6)
STUCK_DATE = TODAY - timedelta(days=21)
SHIFT_ENQUEUE = "recurring_orders.services.closure_shift.enqueue"


@patch(SHIFT_ENQUEUE, MagicMock())
class UnstickCommandTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        self.template_order = _make_template_order(
            self.tenant, self.customer, product, self.location
        )
        self.schedule = _make_schedule(
            self.tenant, self.customer, self.template_order, next_run=STUCK_DATE
        )

    def _run(self, *args: str) -> str:
        out = StringIO()
        call_command("unstick_recurring_schedules", *args, stdout=out)
        return out.getvalue()

    def test_dry_run_shows_the_proposal_and_changes_nothing(self) -> None:
        output = self._run()

        self.assertIn(str(self.schedule.id), output)
        self.assertIn(self.customer.name, output)
        self.assertIn(STUCK_DATE.isoformat(), output)
        self.assertIn("2026-05-13", output)  # eerste wekelijkse afhaal na vandaag
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, STUCK_DATE)
        self.assertFalse(AuditLog.objects.filter(action="next_run_date_changed").exists())

    def test_explicit_dry_run_flag_behaves_the_same(self) -> None:
        self._run("--dry-run")

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, STUCK_DATE)

    def test_apply_moves_the_schedule_and_writes_an_audit_entry(self) -> None:
        output = self._run("--apply")

        self.assertIn("VERZET", output)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 13))
        entry = AuditLog.objects.get(action="next_run_date_changed")
        self.assertEqual(entry.field_changes["next_run_date"]["new"], "2026-05-13")

    def test_apply_and_dry_run_together_is_refused(self) -> None:
        with self.assertRaises(CommandError):
            self._run("--apply", "--dry-run")

    def test_schedule_on_a_future_date_is_not_touched(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            next_run_date=TODAY + timedelta(days=7)
        )

        output = self._run()

        self.assertIn("Geen vastzitters gevonden.", output)

    def test_schedule_today_is_not_a_stuck_one(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=TODAY)

        self.assertIn("Geen vastzitters gevonden.", self._run())

    def test_inactive_schedule_is_left_alone(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(is_active=False)

        self.assertIn("Geen vastzitters gevonden.", self._run())

    def test_a_refused_schedule_does_not_stop_the_rest(self) -> None:
        second = _make_schedule(
            self.tenant,
            self.customer,
            _make_template_order(
                self.tenant,
                self.customer,
                _make_product(self.tenant, self.vat_laag, self.price_category),
                self.location,
            ),
            next_run=STUCK_DATE,
        )
        target = (
            "recurring_orders.management.commands.unstick_recurring_schedules.update_next_run_date"
        )
        with patch(target, side_effect=[Exception("dag zit vol"), None]):
            output = self._run("--apply")

        self.assertIn("GEWEIGERD", output)
        self.assertIn("dag zit vol", output)
        self.assertIn("VERZET", output)
        self.assertIn(str(second.id), output)

    def test_unknown_tenant_slug_is_an_error_not_a_silent_empty_run(self) -> None:
        with self.assertRaises(CommandError):
            self._run("--tenant=bestaat-niet")


@patch(SHIFT_ENQUEUE, MagicMock())
class UnstickCommandTenantScopeTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        location = _make_pickup_location(self.tenant)
        template_order = _make_template_order(self.tenant, self.customer, product, location)
        self.schedule = _make_schedule(
            self.tenant, self.customer, template_order, next_run=STUCK_DATE
        )

    def _run(self, *args: str) -> str:
        out = StringIO()
        call_command("unstick_recurring_schedules", *args, stdout=out)
        return out.getvalue()

    def test_tenant_flag_limits_the_scope(self) -> None:
        output = self._run(f"--tenant={self.other_tenant.slug}")

        self.assertIn("Geen vastzitters gevonden.", output)
        self.assertNotIn(self.customer.name, output)

    def test_other_tenants_schedules_never_appear_in_the_output(self) -> None:
        output = self._run(f"--tenant={self.tenant.slug}")

        self.assertIn(self.customer.name, output)
        self.assertNotIn(self.other_customer.name, output)
