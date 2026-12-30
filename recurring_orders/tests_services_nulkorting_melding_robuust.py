"""De melding "overgeslagen" in een eigen savepoint en met een titel die past (koude blik 5, 3)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.db import DatabaseError

from alerts.models import Alert
from customers.models import Customer
from recurring_orders.services import generate_due_order
from recurring_orders.tests_services_nulkorting import _NulklantBron


@patch("recurring_orders.services.generate.enqueue")
class MeldingRobuustTests(_NulklantBron):
    def _overslaan(self) -> object:
        schedule = self._maak()
        self.account.discount_percentage = Decimal("50.00")
        self.account.save(update_fields=["discount_percentage"])
        schedule.refresh_from_db()
        self.assertIsNone(generate_due_order(schedule))
        return schedule

    def test_titel_past_altijd_in_het_veld(self, _e: MagicMock) -> None:
        # Langste naam die het klantveld toelaat; met de rest van de zin te lang voor de titel.
        self.customer.name = "B" * int(Customer._meta.get_field("name").max_length or 0)
        self.customer.save(update_fields=["name"])
        self._overslaan()
        melding = Alert.objects.for_tenant(self.tenant).get()
        self.assertLessEqual(
            len(melding.title), int(Alert._meta.get_field("title").max_length or 0)
        )

    def test_fout_bij_de_melding_breekt_de_run_niet(self, _e: MagicMock) -> None:
        schedule = self._maak()
        self.account.discount_percentage = Decimal("50.00")
        self.account.save(update_fields=["discount_percentage"])
        schedule.refresh_from_db()
        run_date = schedule.next_run_date
        with patch("alerts.services.AlertService.create", side_effect=DatabaseError("stuk")):
            self.assertIsNone(generate_due_order(schedule))
        schedule.refresh_from_db()
        self.assertGreater(schedule.next_run_date, run_date)
