"""Met de hand verklaren (ADR-0021 regel 4): aangekomen met kenmerk, of opnieuw versturen."""

from __future__ import annotations

from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError

from core.exceptions import AccountingSyncError
from core.models import Tenant
from orders.models import AccountingDelivery, AccountingEntry, DailyRevenue
from orders.services import accounting_delivery_state as state
from orders.services.accounting_delivery_declare import declare_arrived, declare_resend
from orders.services.accounting_sync import sync_daily_revenue
from orders.tests_services_accounting_delivery_wiring import WiringBase

NEW = "300400"


class DeclareBase(WiringBase):
    def _fields(self, row: DailyRevenue) -> tuple[str, str]:
        row.refresh_from_db()
        return row.accounting_sync_status, row.accounting_external_id

    def _state(self, row: DailyRevenue) -> str:
        entry = AccountingEntry.objects.filter(source=row.pk).order_by("-sequence").first()
        assert entry is not None
        return state.entry_state(entry)

    def _arrived(self) -> DailyRevenue:
        row = self._row()
        sync_daily_revenue(row)
        return row


class DeclareArrivedTests(DeclareBase):
    def test_geweigerde_regel_wordt_aangekomen_met_kenmerk_en_naam(self) -> None:
        row = self._refused()
        made = declare_arrived(self.tenant, row.pk, reference=" MEM-12 ", name="Beheerder Een")
        self.assertEqual(self._fields(row), ("synced", "MEM-12"))
        self.assertEqual(self._state(row), state.ARRIVED)
        self.assertEqual((made.origin, made.reason_code), ("admin", "declared"))
        self.assertIn("Beheerder Een", made.reason)
        self.assertEqual((made.administration, made.journal), ("100200", "91"))
        self.plug.calls.clear()
        sync_daily_revenue(row)
        self.assertEqual(self.plug.calls, [])
        self.assertEqual(self._fields(row), ("synced", "MEM-12"))

    def test_zonder_naam_of_kenmerk_geweigerd_en_niets_geschreven(self) -> None:
        row = self._refused()
        before = AccountingDelivery.objects.count()
        for reference, name in (("MEM-12", "  "), ("", "Beheerder Een")):
            with self.assertRaises(AccountingSyncError):
                declare_arrived(self.tenant, row.pk, reference=reference, name=name)
        with self.assertRaises(AccountingSyncError):
            declare_resend(self.tenant, row.pk, name="")
        self.assertEqual(AccountingDelivery.objects.count(), before)
        self.assertEqual(self._fields(row), ("failed", ""))

    def test_alleen_voor_de_genoemde_bakkerij(self) -> None:
        row = self._refused()
        other = Tenant.objects.create(name="Andere zaak", slug="andere-zaak")
        with self.assertRaises(AccountingSyncError):
            declare_arrived(other, row.pk, reference="MEM-12", name="Beheerder Een")
        self.assertEqual(self._fields(row), ("failed", ""))

    def test_wat_al_is_aangekomen_op_deze_plek_wordt_niet_nog_eens_verklaard(self) -> None:
        row = self._arrived()
        with self.assertRaisesRegex(AccountingSyncError, "al als aangekomen"):
            declare_arrived(self.tenant, row.pk, reference="MEM-12", name="Beheerder Een")

    def test_dagomzet_zonder_regel_wordt_geweigerd(self) -> None:
        row = self._row()
        with self.assertRaisesRegex(AccountingSyncError, "geen geldende boekingsregel"):
            declare_resend(self.tenant, row.pk, name="Beheerder Een")


class AfterMoveTests(DeclareBase):
    """Beheer heeft de administratie gewisseld; de pogingen staan nog op de oude."""

    def test_staat_in_de_nieuwe_administratie_met_kenmerk(self) -> None:
        row = self._arrived()
        self.plug.administration = NEW
        made = declare_arrived(self.tenant, row.pk, reference="NIEUW-7", name="Beheerder Een")
        self.assertEqual(made.administration, NEW)
        self.assertEqual(self._fields(row), ("synced", "NIEUW-7"))
        sync_daily_revenue(row)
        self.assertEqual(self._fields(row), ("synced", "NIEUW-7"))

    def test_staat_daar_niet_opnieuw_versturen_boekt_op_de_nieuwe_plek(self) -> None:
        row = self._arrived()
        self.plug.administration = NEW
        self.plug.books.clear()
        declare_resend(self.tenant, row.pk, name="Beheerder Een")
        self.assertEqual(self._state(row), state.FAILED)
        self.assertEqual(self._fields(row), ("failed", ""))
        self.assertIn(row, state.rows_to_deliver(self.tenant, include_refused=False))
        sync_daily_revenue(row)
        self.assertEqual(self._fields(row), ("synced", f"ref-{row.pk}"))
        last = AccountingDelivery.objects.filter(entry__source=row.pk, state="started").last()
        assert last is not None
        self.assertEqual(last.administration, NEW)

    def test_zonder_verklaring_start_er_op_de_nieuwe_plek_niets(self) -> None:
        row = self._refused()
        self.plug.administration = NEW
        self.plug.calls.clear()
        sync_daily_revenue(row, origin="button")
        self.assertNotIn("find", self.plug.calls)
        self.assertEqual(state.source_place(self.tenant.pk, row.pk), ("100200", "91"))


class CommandTests(DeclareBase):
    def _run(self, *args: str) -> str:
        out = StringIO()
        call_command("boeking_verklaren", *args, stdout=out)
        return out.getvalue()

    def test_commando_verklaart_aangekomen_en_opnieuw(self) -> None:
        row = self._refused()
        base = ["--tenant", self.tenant.slug, "--dagomzet", str(row.pk), "--naam", "Beheerder Een"]
        self.assertIn("MEM-12", self._run(*base, "--aangekomen", "--kenmerk", "MEM-12"))
        self.assertEqual(self._fields(row), ("synced", "MEM-12"))
        self.assertIn("opnieuw versturen", self._run(*base, "--opnieuw"))
        self.assertEqual(self._fields(row), ("failed", ""))

    def test_commando_weigert_zonder_kenmerk_en_bij_een_onbekende_bakkerij(self) -> None:
        row = self._refused()
        base = ["--dagomzet", str(row.pk), "--naam", "Beheerder Een", "--aangekomen"]
        with self.assertRaises(CommandError):
            self._run("--tenant", self.tenant.slug, *base)
        with self.assertRaises(CommandError):
            self._run("--tenant", "bestaat-niet", *base, "--kenmerk", "MEM-12")
        self.assertEqual(self._fields(row), ("failed", ""))
