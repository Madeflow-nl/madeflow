"""De staat van een boekingsregel en de keuze van wat er nog verstuurd moet worden."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, AccountingDelivery, AccountingEntry, DailyRevenue
from orders.services import accounting_delivery_state as state
from orders.services.accounting_delivery_state import entry_state, rows_to_deliver
from orders.services.accounting_entries import record_entry

DAG = date(2027, 2, 1)
LINES = [{"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}]


class StateBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        AccountingConfig.objects.create(tenant=self.tenant, provider="exact", list_from=DAG)

    def _entry(self, day: date = DAG) -> AccountingEntry:
        row = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=day,
            total_incl_vat=Decimal("109.00"),
            ledger_vat_breakdown=LINES,
            payment_breakdown=[{"method": "mollie", "amount": "109.00"}],
        )
        entry = record_entry(row).entry
        assert entry is not None
        return entry

    def _step(
        self, entry: AccountingEntry, step: str, started: AccountingDelivery | None = None
    ) -> AccountingDelivery:
        return AccountingDelivery.objects.create(
            tenant=self.tenant,
            entry=entry,
            provider="exact",
            state=step,
            started=started,
            origin="night_run",
        )

    def _attempt(self, entry: AccountingEntry, outcome: str) -> None:
        self._step(entry, outcome, self._step(entry, "started"))


class EntryStateTests(StateBase):
    def test_zonder_poging_leeg_en_anders_de_laatste_afloop(self) -> None:
        entry = self._entry()
        self.assertEqual(entry_state(entry), "")
        for outcome in ("failed", "refused", "unknown"):
            self._attempt(entry, outcome)
            self.assertEqual(entry_state(AccountingEntry.objects.get(pk=entry.pk)), outcome)

    def test_aangekomen_is_een_eindstand(self) -> None:
        entry = self._entry()
        slow = self._step(entry, "started")
        self._attempt(entry, "arrived")
        self._step(entry, "unknown", slow)
        self.assertEqual(entry_state(AccountingEntry.objects.get(pk=entry.pk)), state.ARRIVED)

    def test_gestart_zonder_afloop_loopt_een_kwartier_en_is_daarna_onbekend(self) -> None:
        entry = self._entry()
        self._step(entry, "started")
        self.assertEqual(entry_state(entry), state.STARTED)
        later = timezone.now() + state.STALE_AFTER + timedelta(minutes=1)
        with patch.object(timezone, "now", return_value=later):
            self.assertEqual(entry_state(AccountingEntry.objects.get(pk=entry.pk)), state.UNKNOWN)


class RowsToDeliverTests(StateBase):
    def test_de_lijst_kiest_en_weigeringen_alleen_op_verzoek(self) -> None:
        fresh, failed, unknown, refused, arrived, busy = (self._entry() for _ in range(6))
        for entry, outcome in ((failed, "failed"), (unknown, "unknown"), (refused, "refused")):
            self._attempt(entry, outcome)
        self._attempt(arrived, "arrived")
        self._step(busy, "started")
        night = [r.pk for r in rows_to_deliver(self.tenant, include_refused=False)]
        self.assertEqual(night, [fresh.source, failed.source, unknown.source])
        button = [r.pk for r in rows_to_deliver(self.tenant, include_refused=True)]
        self.assertEqual(button, [fresh.source, failed.source, unknown.source, refused.source])

    def test_het_oude_statusveld_telt_niet_mee(self) -> None:
        entry = self._entry()
        DailyRevenue.objects.filter(pk=entry.source).update(accounting_sync_status="synced")
        self.assertEqual(len(rows_to_deliver(self.tenant, include_refused=False)), 1)

    def test_ingetrokken_regel_periode_en_andere_bakkerij(self) -> None:
        entry = self._entry()
        later = (DAG + timedelta(days=5), DAG + timedelta(days=9))
        self.assertEqual(rows_to_deliver(self.tenant, include_refused=True, date_range=later), [])
        self.assertEqual(
            len(rows_to_deliver(self.tenant, include_refused=True, date_range=(DAG, DAG))), 1
        )
        self.assertEqual(rows_to_deliver(self.other_tenant, include_refused=True), [])
        AccountingEntry.objects.create(
            tenant=self.tenant,
            kind=entry.kind,
            source=entry.source,
            sequence=2,
            withdrawn=True,
            field_version=entry.field_version,
            revenue_date=DAG,
            booking_date=DAG,
            content={},
            fingerprint="ingetrokken",
        )
        self.assertEqual(rows_to_deliver(self.tenant, include_refused=True), [])
