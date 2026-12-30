"""Motor: get_available_dates en is_pickup_date_available kennen de locatieperiode."""

from __future__ import annotations

from datetime import date, datetime

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import PickupLocation
from orders.services.available_dates import get_available_dates, is_pickup_date_available

ZATERDAG = date(2026, 9, 19)


class AvailableDatesLocationPeriodTests(FrozenTimeMixin, MadeFlowTestCase):
    FIXED_NOW = datetime(2026, 9, 14, 9, 0, 0)  # maandag

    def setUp(self) -> None:
        super().setUp()
        self.markt = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt",
            open_days=[6],
            available_from=ZATERDAG,
            available_until=date(2026, 9, 26),
        )

    def test_get_available_dates_filtert_op_periode(self) -> None:
        dates = get_available_dates(
            cutoff_time=None, open_days=[6], order_cutoff_days=1, location=self.markt
        )
        self.assertEqual(dates, [ZATERDAG, date(2026, 9, 26)])

    def test_zonder_periode_geen_extra_filter(self) -> None:
        winkel = PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        with_location = get_available_dates(
            cutoff_time=None, open_days=[6], order_cutoff_days=1, location=winkel
        )
        without = get_available_dates(cutoff_time=None, open_days=[6], order_cutoff_days=1)
        self.assertEqual(with_location, without)

    def test_is_pickup_date_available_weigert_buiten_periode(self) -> None:
        def available(on_date: date) -> bool:
            return is_pickup_date_available(
                on_date, self.markt, self.tenant, cutoff_time=None, order_cutoff_days=1
            )

        self.assertTrue(available(ZATERDAG))
        self.assertTrue(available(date(2026, 9, 26)))
        self.assertFalse(available(date(2026, 10, 3)))
