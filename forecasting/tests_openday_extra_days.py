"""openday: een extra open dag van een locatie telt als open dag."""

from __future__ import annotations

from datetime import date

from announcements.models import Announcement
from core.test_base import TwoTenantTestCase
from forecasting.services.openday import closed_dates, is_open
from orders.models import PickupLocation

WOENSDAG = date(2026, 12, 23)
EXTRA = {"2026-12-23": {"from": "08:00", "until": "13:00"}}


class OpenDayExtraDayTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Voorbeeld",
            open_days=[4, 5, 6, 7],
            extra_open_days=EXTRA,
        )

    def test_extra_dag_is_open_en_andere_woensdag_dicht(self) -> None:
        self.assertTrue(is_open(self.tenant, WOENSDAG))
        self.assertFalse(is_open(self.tenant, date(2026, 12, 16)))

    def test_closed_dates_bevat_de_extra_dag_niet(self) -> None:
        dicht = closed_dates(self.tenant, date(2026, 12, 14), date(2026, 12, 27))
        self.assertNotIn(WOENSDAG, dicht)
        self.assertIn(date(2026, 12, 16), dicht)  # gewone dichte woensdag
        self.assertIn(date(2026, 12, 22), dicht)  # dinsdag

    def test_sluiting_op_de_extra_dag_wint(self) -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="Dicht",
            body="Dicht",
            start_date=WOENSDAG,
            end_date=WOENSDAG,
            is_active=True,
            blocks_orders=True,
        )
        self.assertFalse(is_open(self.tenant, WOENSDAG))
        self.assertIn(WOENSDAG, closed_dates(self.tenant, WOENSDAG, WOENSDAG))

    def test_extra_dag_van_inactieve_locatie_telt_niet(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Open", open_days=[4, 5, 6, 7])
        self.winkel.is_active = False
        self.winkel.save(update_fields=["is_active"])
        self.assertFalse(is_open(self.tenant, WOENSDAG))

    def test_extra_dag_van_andere_tenant_telt_niet(self) -> None:
        PickupLocation.objects.create(
            tenant=self.other_tenant, name="Andere bakkerij", open_days=[4, 5, 6, 7]
        )
        self.assertFalse(is_open(self.other_tenant, WOENSDAG))
        self.assertIn(WOENSDAG, closed_dates(self.other_tenant, WOENSDAG, WOENSDAG))
