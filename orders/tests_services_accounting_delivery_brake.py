"""De rem van de verzenddeur en het stopsein bij geen toegang (ADR-0021 regel 4)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin
from orders.management.commands.generate_daily_revenue import Command as NightRun
from orders.models import AccountingDelivery, DailyRevenue
from orders.services import accounting_delivery_state as state
from orders.services.accounting_entries import record_entry
from orders.services.providers.contract import DeliveryNotSent, DeliveryRefused, FoundBooking
from orders.tests_services_accounting_delivery import DAG, DoorBase
from orders.tests_services_accounting_delivery_wiring import WiringBase


class BrakeTests(FrozenTimeMixin, DoorBase):
    def _refuse(self, times: int, origin: str = "night_run") -> DailyRevenue:
        row = self._row()
        self.plug.post_error = DeliveryRefused("Periode afgesloten")
        for _ in range(times):
            self._deliver(row, origin)
        self.plug.post_error = None
        return row

    def test_drie_weigeringen_houden_elke_poging_tegen_ook_via_de_knop(self) -> None:
        row = self._refuse(3)
        self.plug.calls.clear()
        for origin in ("night_run", "button"):
            result = self._deliver(row, origin)
            self.assertEqual((result.outcome, result.stop_run), (state.NOT_STARTED, True))
        other = self._row(date=DAG + timedelta(days=1))
        self.assertTrue(self._deliver(other, "button").stop_run)
        self.assertEqual(self._states(other), [])
        self.assertNotIn("find", self.plug.calls)
        self.assertEqual(self._states(row).count("started"), 3)

    def test_twee_weigeringen_remmen_nog_niet(self) -> None:
        row = self._refuse(2)
        self.assertEqual(self._deliver(row).outcome, state.ARRIVED)

    def test_na_het_uur_kan_het_weer(self) -> None:
        row = self._refuse(3)
        later = timezone.now() + timedelta(minutes=61)
        with patch("django.utils.timezone.now", return_value=later):
            self.assertEqual(self._deliver(row).outcome, state.ARRIVED)

    def test_andere_inhoud_telt_niet_mee(self) -> None:
        row = self._row()
        self.plug.books[row.pk] = FoundBooking("ref-anders", DAG, {"btw-3": row.total_incl_vat})
        for _ in range(3):
            self.assertEqual(self._deliver(row).outcome, state.REFUSED)
        self.assertFalse(state.brake_on(self.tenant.pk, "exact", "100200"))
        del self.plug.books[row.pk]
        self.assertEqual(self._deliver(row).outcome, state.ARRIVED)

    def test_een_weigering_van_het_opzoeken_telt_mee(self) -> None:
        row = self._row()
        self.plug.find_error = DeliveryRefused("Ongeldige vraag")
        for _ in range(3):
            self._deliver(row)
        self.plug.find_error = None
        self.assertEqual(self._deliver(row).outcome, state.NOT_STARTED)

    def test_de_rem_geldt_per_administratie_en_per_bakkerij(self) -> None:
        self._refuse(3)
        self.assertTrue(state.brake_on(self.tenant.pk, "exact", "100200"))
        self.assertFalse(state.brake_on(self.tenant.pk, "exact", "300400"))
        self.assertFalse(state.brake_on(self.tenant.pk + 1, "exact", "100200"))

    def test_geen_toegang_geeft_het_stopsein(self) -> None:
        row = self._row()
        self.plug.find_error = DeliveryRefused("Niet ingelogd", access_denied=True)
        result = self._deliver(row)
        self.assertEqual((result.outcome, result.stop_run), (state.REFUSED, True))

    def test_te_veel_aanroepen_geeft_het_stopsein(self) -> None:
        """Na een limietweigering (429) geeft elke volgende aanroep dezelfde fout."""
        row = self._row()
        self.plug.find_error = DeliveryNotSent("Te veel aanroepen", rate_limited=True)
        result = self._deliver(row)
        self.assertEqual((result.outcome, result.stop_run), (state.FAILED, True))

    def test_gewoon_niet_verstuurd_geeft_geen_stopsein(self) -> None:
        row = self._row()
        self.plug.post_error = DeliveryNotSent("Onderhoudsvenster")
        self.assertFalse(self._deliver(row).stop_run)

    def test_een_gewone_weigering_geeft_geen_stopsein(self) -> None:
        row = self._row()
        self.plug.post_error = DeliveryRefused("Periode afgesloten")
        self.assertFalse(self._deliver(row).stop_run)


class StopRunTests(WiringBase):
    def _attempts(self, row: DailyRevenue) -> int:
        return AccountingDelivery.objects.filter(entry__source=row.pk, state="started").count()

    def test_te_veel_aanroepen_stopt_de_nachtrun_meteen(self) -> None:
        first, second = self._row(4), self._row(3)
        record_entry(first)
        record_entry(second)
        self.plug.find_error = DeliveryNotSent("Te veel aanroepen", rate_limited=True)
        NightRun()._sync_pending(self.tenant, dry_run=False)
        self.assertEqual((self._attempts(first), self._attempts(second)), (1, 0))

    def test_geweigerde_toegang_stopt_de_nachtrun_meteen(self) -> None:
        first, second = self._row(4), self._row(3)
        record_entry(first)
        record_entry(second)
        self.plug.find_error = DeliveryRefused("Niet ingelogd", access_denied=True)
        NightRun()._sync_pending(self.tenant, dry_run=False)
        self.assertEqual((self._attempts(first), self._attempts(second)), (1, 0))
        self.assertEqual(self._status(second), "pending")
