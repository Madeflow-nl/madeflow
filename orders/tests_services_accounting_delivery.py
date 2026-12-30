"""De verzenddeur (ADR-0021 regel 4), met een nepstekker die opzoeken en boeken kent."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingDelivery, AccountingEntry, DailyRevenue
from orders.services import accounting_delivery as door
from orders.services import accounting_delivery_state as state
from orders.services import accounting_entries as entries
from orders.services.accounting_delivery import deliver_daily_revenue
from orders.services.providers.contract import (
    DeliveryNoAnswer,
    DeliveryNotSent,
    DeliveryRefused,
    FoundBooking,
    ListBooking,
)

DAG = date(2027, 2, 1)
LINES = [{"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}]


class FakePlug:
    """Nepstekker: een dagboek in het geheugen, met instelbare fouten."""

    def __init__(self) -> None:
        self.books: dict[int, FoundBooking] = {}
        self.calls: list[str] = []
        self.find_error: Exception | None = None
        self.post_error: Exception | None = None
        self.post_lands_anyway = False
        self.missing: list[str] = []
        self.build_error: Exception | None = None
        self.administration = "100200"

    def setup_missing(self, config: Any) -> list[str]:
        return self.missing

    def list_place(self, config: Any) -> tuple[str, str]:
        return self.administration, "91"

    def build_list_booking(self, config: Any, entry: AccountingEntry) -> ListBooking:
        self.calls.append("build")
        if self.build_error:
            raise self.build_error
        return ListBooking(
            administration=self.administration,
            journal="91",
            number=entry.source,
            booking_date=entry.booking_date,
            amounts={"btw-3": entry.total_incl_vat, "rek-online": entry.total_incl_vat},
        )

    def find_list_booking(self, config: Any, booking: ListBooking) -> FoundBooking | None:
        self.calls.append("find")
        if self.find_error:
            raise self.find_error
        return self.books.get(booking.number)

    def post_list_booking(self, config: Any, booking: ListBooking) -> str:
        self.calls.append("post")
        landed = FoundBooking(f"ref-{booking.number}", booking.booking_date, dict(booking.amounts))
        if self.post_error:
            if self.post_lands_anyway:
                self.books[booking.number] = landed
            raise self.post_error
        self.books[booking.number] = landed
        return landed.reference


class DoorBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, list_from=DAG, books_from=DAG
        )
        self.plug = FakePlug()

    def _row(self, total: str = "109.00", **extra: Any) -> DailyRevenue:
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "date": DAG,
            "total_incl_vat": Decimal(total),
            "ledger_vat_breakdown": LINES if Decimal(total) else [],
            "payment_breakdown": [{"method": "mollie", "amount": total}],
        }
        return DailyRevenue.objects.create(**(fields | extra))

    def _deliver(self, row: DailyRevenue, origin: str = "night_run") -> door.DeliveryResult:
        return deliver_daily_revenue(row, self.config, self.plug, origin=origin)

    def _open_start(self, row: DailyRevenue) -> AccountingEntry:
        """Een poging die begonnen is en nog geen afloop heeft (een andere run is bezig)."""
        entry = entries.record_entry(row).entry
        assert entry is not None
        AccountingDelivery.objects.create(
            tenant=self.tenant,
            entry=entry,
            provider="exact",
            administration="100200",
            journal="91",
            state="started",
            origin="night_run",
        )
        return entry

    def _states(self, row: DailyRevenue) -> list[str]:
        rows = AccountingDelivery.objects.filter(entry__source=row.pk).order_by("created_at", "pk")
        return [r.state for r in rows]

    def _fields(self, row: DailyRevenue) -> tuple[str, str]:
        row.refresh_from_db()
        return row.accounting_sync_status, row.accounting_external_id


class NoAttemptTests(DoorBase):
    def test_voor_de_ingangsdatum_geen_regel_en_geen_poging(self) -> None:
        row = self._row(date=DAG - timedelta(days=1))
        self.assertEqual(self._deliver(row).outcome, state.OUT_OF_SCOPE)
        self.assertEqual(self._states(row), [])
        self.assertEqual(self._fields(row), ("out_of_scope", ""))
        self.assertEqual(self.plug.calls, [])

    def test_afgekeurde_boeking_start_geen_poging_en_laat_de_bron_vrij(self) -> None:
        row = self._row()
        self.plug.build_error = AccountingSyncError("Kies een rekening voor online betalingen.")
        result = self._deliver(row)
        self.assertEqual(
            (result.outcome, result.reason[:17]), (state.NOT_STARTED, "Kies een rekening")
        )
        self.assertEqual(self._states(row), [])
        self.assertEqual(self._fields(row), ("pending", ""))
        self.assertEqual(self.plug.calls, ["build"])

    def test_onvolledige_inrichting_start_geen_poging(self) -> None:
        row = self._row()
        self.plug.missing = ["Kies het dagboek voor de dagomzet."]
        self.assertEqual(self._deliver(row).outcome, state.NOT_STARTED)
        self.assertEqual((self._states(row), self.plug.calls), ([], []))

    def test_vastleggen_mislukt_start_geen_poging(self) -> None:
        row = self._row()
        with patch.object(entries, "record_entry", side_effect=RuntimeError("stuk")):
            self.assertEqual(self._deliver(row).outcome, state.NOT_STARTED)
        self.assertEqual(self._states(row), [])

    def test_regel_met_alleen_nullen_wordt_niet_verstuurd_en_niet_gemeld(self) -> None:
        row = self._row("0.00")
        self.assertEqual(self._deliver(row).outcome, state.OUT_OF_SCOPE)
        self.assertEqual(self._states(row), [])
        self.assertEqual(self._fields(row), ("out_of_scope", ""))
        self.assertNotIn("find", self.plug.calls)

    def test_lopende_poging_jonger_dan_een_kwartier_houdt_een_tweede_tegen(self) -> None:
        row = self._row()
        self._open_start(row)
        self.assertEqual(self._deliver(row).outcome, state.BUSY)
        self.assertEqual(self.plug.calls, [])

    def test_eerdere_poging_naar_een_andere_administratie_start_niets(self) -> None:
        row = self._row()
        self.plug.find_error = DeliveryNotSent("limiet")
        self._deliver(row)
        self.plug.find_error = None
        self.plug.administration = "999999"
        result = self._deliver(row)
        self.assertEqual(result.outcome, state.NOT_STARTED)
        self.assertIn("andere administratie", result.reason)
        self.assertEqual(self._states(row), ["started", "failed"])


class OutcomeTests(DoorBase):
    def test_niet_gevonden_en_geboekt_is_aangekomen_met_de_oude_velden(self) -> None:
        row = self._row()
        self.assertEqual(self._deliver(row).outcome, state.ARRIVED)
        self.assertEqual(self.plug.calls, ["build", "find", "post"])
        self.assertEqual(self._states(row), ["started", "arrived"])
        self.assertEqual(self._fields(row), ("synced", f"ref-{row.pk}"))
        started = AccountingDelivery.objects.get(entry__source=row.pk, state="started")
        self.assertEqual((started.administration, started.journal), ("100200", "91"))

    def test_gevonden_en_gelijk_is_aangekomen_zonder_te_boeken(self) -> None:
        row = self._row()
        amounts = {"btw-3": Decimal("109.00"), "rek-online": Decimal("109.00")}
        self.plug.books[row.pk] = FoundBooking("al-geboekt", DAG, amounts)
        self.assertEqual(self._deliver(row).outcome, state.ARRIVED)
        self.assertNotIn("post", self.plug.calls)
        self.assertEqual(self._fields(row), ("synced", "al-geboekt"))

    def test_gevonden_en_ongelijk_is_geweigerd_met_andere_inhoud(self) -> None:
        row = self._row()
        self.plug.books[row.pk] = FoundBooking("vreemd", DAG, {"btw-3": Decimal("1.00")})
        self.assertEqual(self._deliver(row).outcome, state.REFUSED)
        refused = AccountingDelivery.objects.get(entry__source=row.pk, state="refused")
        self.assertEqual(refused.reason_code, "other_content")
        self.assertNotIn("post", self.plug.calls)
        self.assertEqual(self._fields(row), ("failed", ""))

    def test_weigering_bij_boeken_zoekt_opnieuw_op(self) -> None:
        row = self._row()
        self.plug.post_error = DeliveryRefused("Boekstuknummer in gebruik")
        self.plug.post_lands_anyway = True
        self.assertEqual(self._deliver(row).outcome, state.ARRIVED)
        self.assertEqual(self.plug.calls, ["build", "find", "post", "find"])

    def test_weigering_zonder_boeking_is_geweigerd_met_de_tekst_van_het_pakket(self) -> None:
        row = self._row()
        self.plug.post_error = DeliveryRefused("Periode afgesloten")
        self.assertEqual(self._deliver(row).outcome, state.REFUSED)
        refused = AccountingDelivery.objects.get(entry__source=row.pk, state="refused")
        self.assertEqual(
            (refused.reason_code, refused.reason), ("refused_by_provider", "Periode afgesloten")
        )

    def test_geen_toegang_is_geweigerd_zonder_opnieuw_opzoeken(self) -> None:
        row = self._row()
        self.plug.post_error = DeliveryRefused("niet ingelogd", access_denied=True)
        self._deliver(row)
        refused = AccountingDelivery.objects.get(entry__source=row.pk, state="refused")
        self.assertEqual(refused.reason_code, "access_denied")
        self.assertEqual(self.plug.calls, ["build", "find", "post"])

    def test_geen_antwoord_en_onverwachte_fout_bij_boeken_zijn_onbekend(self) -> None:
        for error in (DeliveryNoAnswer("time-out"), RuntimeError("onverwacht")):
            with self.subTest(error=type(error).__name__):
                row = self._row()
                self.plug.post_error = error
                self.assertEqual(self._deliver(row).outcome, state.UNKNOWN)
                self.assertEqual(self._fields(row), ("failed", ""))

    def test_niet_verstuurd_en_mislukt_opzoeken_zijn_mislukt(self) -> None:
        row = self._row()
        self.plug.post_error = DeliveryNotSent("onderhoudsvenster")
        self.assertEqual(self._deliver(row).outcome, state.FAILED)
        other = self._row()
        self.plug.find_error = RuntimeError("opzoeken faalde")
        self.assertEqual(self._deliver(other).outcome, state.FAILED)
        self.assertNotIn("post", self.plug.calls[-2:])
