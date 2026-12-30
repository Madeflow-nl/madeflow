"""De verzenddeur: wat nooit mag gebeuren (dubbel boeken, opgeven, een eindstand terugdraaien)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from orders.models import AccountingDelivery, AccountingEntry, DailyRevenue
from orders.services import accounting_delivery as door
from orders.services import accounting_delivery_state as state
from orders.services.accounting_delivery_state import entry_state
from orders.services.providers.contract import DeliveryNoAnswer, DeliveryNotSent, DeliveryRefused
from orders.tests_services_accounting_delivery import DoorBase


class NeverTests(DoorBase):
    def test_onbekend_wordt_bij_de_volgende_poging_gevonden_en_niet_dubbel_geboekt(self) -> None:
        row = self._row()
        self.plug.post_error = DeliveryNoAnswer("time-out")
        self.plug.post_lands_anyway = True
        self._deliver(row)
        self.plug.post_error = None
        self.assertEqual(self._deliver(row).outcome, state.ARRIVED)
        self.assertEqual(self.plug.calls.count("post"), 1)
        self.assertEqual(self._states(row), ["started", "unknown", "started", "arrived"])

    def test_dit_pad_geeft_nooit_op(self) -> None:
        row = self._row()
        self.plug.post_error = DeliveryRefused("Periode afgesloten")
        with patch.object(DailyRevenue, "mark_sync_failed") as gave_up:
            for _ in range(7):
                self._deliver(row)
        gave_up.assert_not_called()
        self.assertEqual(self._fields(row)[0], "failed")

    def test_trage_afloop_na_aangekomen_verandert_staat_en_oude_velden_niet(self) -> None:
        row = self._row()
        self._deliver(row)
        entry = AccountingEntry.objects.get(source=row.pk)
        slow = AccountingDelivery.objects.filter(entry=entry, state="started").get()
        door._finish(
            row, self.config, slow, door._Outcome(state.UNKNOWN, "no_answer", "traag"), None
        )
        self.assertEqual(entry_state(entry), state.ARRIVED)
        self.assertEqual(self._fields(row), ("synced", f"ref-{row.pk}"))

    def test_stap_1_zet_de_oude_velden_opnieuw(self) -> None:
        row = self._row()
        self._deliver(row)
        DailyRevenue.objects.filter(pk=row.pk).update(
            accounting_sync_status="pending", accounting_external_id=""
        )
        row.refresh_from_db()
        self.plug.calls.clear()
        self.assertEqual(self._deliver(row).outcome, state.ARRIVED)
        self.assertEqual(self.plug.calls, [])
        self.assertEqual(self._fields(row), ("synced", f"ref-{row.pk}"))

    def test_verstuurd_wordt_de_regel_ook_als_de_rij_daarna_verandert(self) -> None:
        row = self._row()
        self.plug.post_error = DeliveryNotSent("limiet")
        self._deliver(row)
        self.plug.post_error = None
        DailyRevenue.objects.filter(pk=row.pk).update(total_incl_vat=Decimal("500.00"))
        row.refresh_from_db()
        self._deliver(row)
        self.assertEqual(self.plug.books[row.pk].amounts["btw-3"], Decimal("109.00"))
