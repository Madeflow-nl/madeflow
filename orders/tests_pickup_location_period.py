"""Tests voor de beschikbaarheidsperiode op PickupLocation."""

from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation

# 19 september 2026 is een zaterdag.
ZATERDAG = date(2026, 9, 19)


class PickupLocationPeriodTests(MadeFlowTestCase):
    """is_within_period, is_open_on, is_temporary en de model-clean."""

    def _location(self, **kwargs: object) -> PickupLocation:
        return PickupLocation(tenant=self.tenant, name="Markt", **kwargs)

    def test_zonder_periode_altijd_binnen_en_niet_tijdelijk(self) -> None:
        location = self._location()
        self.assertFalse(location.is_temporary)
        self.assertTrue(location.is_within_period(date(2020, 1, 1)))
        self.assertTrue(location.is_within_period(date(2099, 1, 1)))

    def test_periode_grenzen_zijn_inclusief(self) -> None:
        location = self._location(available_from=ZATERDAG, available_until=ZATERDAG)
        self.assertTrue(location.is_temporary)
        self.assertTrue(location.is_within_period(ZATERDAG))
        self.assertFalse(location.is_within_period(date(2026, 9, 18)))
        self.assertFalse(location.is_within_period(date(2026, 9, 20)))

    def test_alleen_begin_of_alleen_einde(self) -> None:
        vanaf = self._location(available_from=ZATERDAG)
        self.assertTrue(vanaf.is_temporary)
        self.assertFalse(vanaf.is_within_period(date(2026, 9, 18)))
        self.assertTrue(vanaf.is_within_period(date(2027, 1, 1)))
        tot = self._location(available_until=ZATERDAG)
        self.assertTrue(tot.is_temporary)
        self.assertTrue(tot.is_within_period(date(2026, 1, 1)))
        self.assertFalse(tot.is_within_period(date(2026, 9, 20)))

    def test_is_open_on_combineert_weekdag_en_periode(self) -> None:
        location = self._location(
            open_days=[6], available_from=date(2026, 9, 14), available_until=date(2026, 9, 27)
        )
        self.assertTrue(location.is_open_on(ZATERDAG))
        self.assertFalse(location.is_open_on(date(2026, 9, 18)))  # vrijdag
        self.assertTrue(location.is_open_on(date(2026, 9, 26)))  # zaterdag in periode
        self.assertFalse(location.is_open_on(date(2026, 10, 3)))  # zaterdag na periode

    def test_is_open_on_zonder_open_days_volgt_alleen_periode(self) -> None:
        location = self._location(available_from=ZATERDAG, available_until=ZATERDAG)
        self.assertTrue(location.is_open_on(ZATERDAG))
        self.assertFalse(location.is_open_on(date(2026, 9, 20)))

    def test_clean_weigert_einde_voor_begin(self) -> None:
        location = self._location(
            available_from=ZATERDAG, available_until=date(2026, 9, 18), type="market"
        )
        with self.assertRaises(ValidationError) as ctx:
            location.full_clean()
        self.assertIn("available_until", ctx.exception.message_dict)

    def test_clean_accepteert_gelijke_datums(self) -> None:
        location = self._location(available_from=ZATERDAG, available_until=ZATERDAG, type="market")
        location.full_clean()  # geen exception


class PickupLocationBookableOnTests(MadeFlowTestCase):
    """bookable_on(): actief en periode nog niet voorbij."""

    def test_filtert_verlopen_en_inactieve_locaties(self) -> None:
        vandaag = date(2026, 9, 20)
        vast = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        toekomst = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt later", available_from=date(2026, 10, 1)
        )
        laatste_dag = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt vandaag", available_until=vandaag
        )
        PickupLocation.objects.create(
            tenant=self.tenant, name="Markt voorbij", available_until=ZATERDAG
        )
        PickupLocation.objects.create(tenant=self.tenant, name="Dicht", is_active=False)

        result = set(PickupLocation.objects.for_tenant(self.tenant).bookable_on(vandaag))

        self.assertEqual(result, {vast, toekomst, laatste_dag})
