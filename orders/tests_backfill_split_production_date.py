"""Tests voor de backfill_split_child_production_date management command.

Eenmalige data-repair voor het 2026-05-22 incident. Tests dekken:
- Dry-run (default): geen wijzigingen
- Apply: production_date correct gezet per tenant.production_lead_days
- Idempotent: tweede run vindt niets meer
- Skip children zonder pickup_date (delivery, niet repareerbaar)
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

from django.core.management import call_command

from orders.models import Order
from orders.tests_split_downstream import SplitDownstreamTestBase


class BackfillSplitProductionDateTests(SplitDownstreamTestBase):
    def _force_null_production_date(self, children: list[Order]) -> None:
        """Simuleer de pre-fix state: production_date is NULL op alle children."""
        for child in children:
            child.production_date = None
            child.save(update_fields=["production_date"])

    def test_dry_run_does_not_modify(self) -> None:
        """Zonder --apply blijft production_date NULL."""
        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])

        children = self._do_split()
        self._force_null_production_date(children)

        out = StringIO()
        call_command("backfill_split_child_production_date", stdout=out)

        for child in children:
            child.refresh_from_db()
            self.assertIsNone(child.production_date)
        self.assertIn("DRY RUN", out.getvalue())

    def test_apply_sets_production_date_lead_days_zero(self) -> None:
        """Met --apply en lead_days=0 wordt production_date = pickup_date."""
        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])

        children = self._do_split()
        self._force_null_production_date(children)

        call_command("backfill_split_child_production_date", "--apply", stdout=StringIO())

        for child in children:
            child.refresh_from_db()
            self.assertEqual(child.production_date, child.pickup_date)

    def test_apply_sets_production_date_with_lead_days(self) -> None:
        """Met lead_days=2 wordt production_date = pickup_date - 2 dagen."""
        self.tenant.production_lead_days = 2
        self.tenant.save(update_fields=["production_lead_days"])

        children = self._do_split()
        self._force_null_production_date(children)

        call_command("backfill_split_child_production_date", "--apply", stdout=StringIO())

        for child in children:
            child.refresh_from_db()
            assert child.pickup_date is not None
            self.assertEqual(child.production_date, child.pickup_date - timedelta(days=2))

    def test_idempotent(self) -> None:
        """Tweede apply-run vindt niets meer."""
        children = self._do_split()
        self._force_null_production_date(children)

        call_command("backfill_split_child_production_date", "--apply", stdout=StringIO())

        out = StringIO()
        call_command("backfill_split_child_production_date", "--apply", stdout=out)
        self.assertIn("0 updated", out.getvalue())

    def test_skips_children_without_pickup_date(self) -> None:
        """Children zonder pickup_date (delivery-flow) worden geskipt, niet gefixt."""
        children = self._do_split()
        self._force_null_production_date(children)
        # Maak één child een "delivery" zonder pickup_date
        children[0].pickup_date = None
        children[0].save(update_fields=["pickup_date"])

        out = StringIO()
        call_command("backfill_split_child_production_date", "--apply", stdout=out)

        children[0].refresh_from_db()
        self.assertIsNone(children[0].production_date)
        self.assertIn("1 skipped", out.getvalue())
