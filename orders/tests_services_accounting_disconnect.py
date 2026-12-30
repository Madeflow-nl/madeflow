"""COMMIT_6d: ontkoppelen met "zelf boeken" voor wat nog niet in het pakket staat.

Keuze eigenaar 26 nov 2026 (1a): een eindstand in de pogingentabel met de naam van wie
ontkoppelde. Het verzendpad slaat hem over, ook voor een later pakket.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.urls import reverse

from core.exceptions import AccountingSyncError
from core.models import ActivityLog, Tenant
from orders.models import AccountingConfig, AccountingDelivery, DailyRevenue
from orders.services.accounting_delivery_state import rows_to_deliver, waiting_entries
from orders.services.accounting_disconnect import disconnect, pending_summary
from orders.services.accounting_entries import record_entry
from orders.services.accounting_readback_notice import ReadbackState
from orders.services.accounting_sync import sync_daily_revenue, sync_invoice
from orders.services.providers.contract import Capabilities
from orders.tests_services_accounting_delivery_wiring import LINES, WiringBase
from orders.tests_services_accounting_scope import _MB_INVOICE, _invoice

_MB_DAY = "orders.services.providers.moneybird.push_daily_revenue"


class DisconnectBase(WiringBase):
    def setUp(self) -> None:
        super().setUp()
        # Een pakket dat ook facturen boekt; zonder dat valt een factuur niet onder "zelf
        # boeken" (6f, keuze 2a; zie tests_services_accounting_disconnect_herstel).
        self.plug.capabilities = Capabilities(daily_revenue_from_list=True, invoices=True)
        self.user.first_name, self.user.last_name = "Bakker", "Een"
        self.user.save(update_fields=["first_name", "last_name"])
        self.config.credentials = {"token": "x"}
        self.config.save(update_fields=["credentials"])
        self.day = self._row(days_ago=3)
        record_entry(self.day)
        self.invoice = _invoice(self.tenant, "2026-0412", self.today - timedelta(days=4))

    def _reconnect(self, provider: str = "exact") -> None:
        # Met grootboekmapping, zodat de oude tak van Moneybird echt tot versturen komt.
        credentials = {"token": "y", "ledger_accounts_mapping": {"8001": "1"}}
        AccountingConfig.objects.filter(pk=self.config.pk).update(
            provider=provider, is_active=True, credentials=credentials, books_from=None
        )
        self.config.refresh_from_db()

    def _start_running(self) -> None:
        """Een verzending die nu loopt: een "gestart" zonder afloop, jonger dan een kwartier."""
        entry = record_entry(self.day).entry
        assert entry is not None
        AccountingDelivery.objects.create(
            tenant=self.tenant, entry=entry, provider="exact", state="started", origin="button"
        )

    def _self_booked_rows(self) -> list[AccountingDelivery]:
        return list(AccountingDelivery.objects.filter(tenant=self.tenant, state="self_booked"))


class DisconnectTests(DisconnectBase):
    def test_open_dag_en_factuur_worden_zelf_boeken_met_de_naam(self) -> None:
        counts = disconnect(self.tenant, self.user)
        self.assertEqual((counts["dagen"], counts["facturen"]), (1, 1))
        [row] = self._self_booked_rows()
        self.assertEqual(
            (row.entry.source, row.actor_id, row.origin), (self.day.pk, self.user.pk, "disconnect")
        )
        self.assertIn("Bakker Een", row.reason)
        self.assertEqual(self._status(self.day), "self_booked")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "self_booked")
        self.config.refresh_from_db()
        self.assertEqual((self.config.is_active, self.config.credentials), (False, {}))
        log = ActivityLog.objects.get(tenant=self.tenant, action="accounting_disconnected")
        self.assertEqual((log.changes["dagen"], log.changes["facturen"]), (1, 1))

    def test_opnieuw_koppelen_van_hetzelfde_pakket_boekt_ze_niet(self) -> None:
        disconnect(self.tenant, self.user)
        self._reconnect()
        self.assertEqual(waiting_entries(self.tenant), {})
        self.assertEqual(rows_to_deliver(self.tenant, include_refused=True), [])
        sync_daily_revenue(self.day, origin="button", actor=self.user)
        self.assertEqual(self.plug.calls, [])
        self.assertEqual(self._status(self.day), "self_booked")

    def test_ook_een_nieuwe_regel_na_een_gewijzigde_dag_vertrekt_niet(self) -> None:
        disconnect(self.tenant, self.user)
        self._reconnect()
        lines = [{**LINES[0], "base": "200.00", "amount": "18.00"}]
        DailyRevenue.objects.filter(pk=self.day.pk).update(ledger_vat_breakdown=lines)
        self.day.refresh_from_db()
        sync_daily_revenue(self.day)
        self.assertEqual(self.plug.calls, [])

    def test_de_eindstand_houdt_ook_als_de_status_terug_op_wachten_gaat(self) -> None:
        disconnect(self.tenant, self.user)
        self._reconnect()
        DailyRevenue.objects.filter(pk=self.day.pk).update(accounting_sync_status="pending")
        self.assertEqual(rows_to_deliver(self.tenant, include_refused=True), [])
        sync_daily_revenue(self.day)
        self.assertEqual(self.plug.calls, [])

    def test_een_open_dag_zonder_regel_op_de_lijst_vertrekt_ook_niet(self) -> None:
        bare = self._row(days_ago=2)  # de nacht legde hem nog niet vast
        disconnect(self.tenant, self.user)
        self._reconnect()
        sync_daily_revenue(bare)
        self.assertEqual(self.plug.calls, [])
        self.assertEqual(self._status(bare), "self_booked")

    def test_een_later_pakket_boekt_ze_ook_niet(self) -> None:
        disconnect(self.tenant, self.user)
        self._reconnect("moneybird")
        with (
            patch(_MB_DAY, return_value="mb-2") as day_push,
            patch(_MB_INVOICE, return_value="mb-3") as invoice_push,
        ):
            sync_daily_revenue(self.day)
            sync_invoice(self.invoice)
            # Tegenproef: een gewone open dag gaat in dezelfde opzet wel naar Moneybird.
            fresh = self._row(days_ago=1)
            sync_daily_revenue(fresh)
        self.assertEqual(day_push.call_count, 1)
        invoice_push.assert_not_called()
        self.assertEqual(self._status(self.day), "self_booked")

    def test_al_geboekt_of_in_een_ander_pakket_valt_er_niet_onder(self) -> None:
        sync_daily_revenue(self.day)  # aangekomen in Exact
        old = self._row(days_ago=5)
        record_entry(old)
        old.mark_synced("mb-1", provider="moneybird")  # de prod-vorm: regel zonder poging
        _invoice(self.tenant, "2026-0400", self.today - timedelta(days=9),
                 accounting_sync_status="failed", accounting_external_id="mb-9")  # fmt: skip
        self.invoice.mark_synced("ex-1", provider="exact")
        # In een ander pakket zonder kenmerk hier (zoals in_other_package het leest).
        _invoice(self.tenant, "2026-0401", self.today - timedelta(days=8),
                 accounting_sync_status="failed", accounting_provider="moneybird")  # fmt: skip
        counts = disconnect(self.tenant, self.user)
        self.assertEqual((counts["dagen"], counts["facturen"]), (0, 0))
        self.assertEqual(self._self_booked_rows(), [])
        self.assertEqual(self._status(old), "synced")

    def test_een_late_afloop_van_een_oude_poging_heft_zelf_boeken_niet_op(self) -> None:
        from orders.services.accounting_delivery_state import entry_state

        disconnect(self.tenant, self.user)
        [mark] = self._self_booked_rows()
        AccountingDelivery.objects.create(
            tenant=self.tenant,
            entry=mark.entry,
            provider="exact",
            state="failed",
            origin="night_run",
        )
        self.assertEqual(entry_state(mark.entry), "self_booked")

    def test_tweede_klik_doet_niets(self) -> None:
        disconnect(self.tenant, self.user)
        self.assertEqual(disconnect(self.tenant, self.user)["dagen"], 0)
        self.assertEqual(len(self._self_booked_rows()), 1)
        self.assertEqual(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="accounting_disconnected"
            ).count(),
            1,
        )

    def test_weigert_zolang_er_een_verzending_loopt(self) -> None:
        self._start_running()
        with self.assertRaises(AccountingSyncError):
            disconnect(self.tenant, self.user)
        self.config.refresh_from_db()
        self.assertTrue(self.config.is_active)
        self.assertEqual(self._status(self.day), "pending")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "pending")

    def test_een_andere_bakkerij_blijft_ongemoeid(self) -> None:
        other = Tenant.objects.create(name="Andere bakkerij", slug="andere-bakkerij-6d")
        theirs = _invoice(other, "2026-0412", self.today)
        disconnect(self.tenant, self.user)
        theirs.refresh_from_db()
        self.assertEqual(theirs.accounting_sync_status, "pending")

    def test_verklaren_na_zelf_boeken_wordt_geweigerd(self) -> None:
        from orders.services.accounting_delivery_declare import declare_arrived, declare_resend

        disconnect(self.tenant, self.user)
        self._reconnect()
        with self.assertRaisesMessage(AccountingSyncError, "zelf"):
            declare_resend(self.tenant, self.day.pk, name="Beheerder Een")
        with self.assertRaisesMessage(AccountingSyncError, "zelf"):
            declare_arrived(self.tenant, self.day.pk, reference="X-1", name="Beheerder Een")


class DisconnectViewTests(DisconnectBase):
    def test_directe_post_zonder_bevestiging_heeft_dezelfde_gevolgen(self) -> None:
        resp = self.client.post(reverse("orders:accounting_disconnect"))
        self.assertEqual(resp.json(), {"success": True})
        self.assertEqual(self._status(self.day), "self_booked")

    def test_lopende_verzending_geeft_een_nette_weigering(self) -> None:
        self._start_running()
        resp = self.client.post(reverse("orders:accounting_disconnect"))
        self.assertEqual(resp.status_code, 409)
        self.assertIn("kwartier", resp.json()["error"])


class ConfirmationRenderTests(DisconnectBase):
    """De bevestiging op de boekhouding-tab (mockup deel E)."""

    def _page(self) -> str:
        resp = self.client.get(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def test_noemt_wat_nog_openstaat_en_waar_je_het_terugvindt(self) -> None:
        html = self._page()
        self.assertIn('data-testid="ontkoppel-bevestiging"', html)
        self.assertIn("2 boekingen staan nog niet in Exact Online", html)
        self.assertIn("Factuur 2026-0412 van", html)
        self.assertIn('onder "zelf boeken"', html)
        self.assertNotIn("Er loopt nog een verzending", html)
        self.assertNotIn("Weet je zeker dat je de boekhoudkoppeling", html)

    def test_zonder_open_boekingen_geen_waarschuwing(self) -> None:
        disconnect(self.tenant, self.user)
        self._reconnect()
        html = self._page()
        self.assertIn('data-testid="ontkoppel-bevestiging"', html)
        self.assertNotIn("nog niet in Exact Online", html)

    def test_lopende_verzending_zet_de_knop_uit(self) -> None:
        self._start_running()
        html = self._page()
        self.assertIn("Er loopt nog een verzending naar Exact Online", html)
        self.assertRegex(html, r'@click="disconnect\(\)"\s+disabled')


class PendingSummaryTests(DisconnectBase):
    def test_noemt_factuur_en_dag_op_datum_en_niets_wijzigt(self) -> None:
        summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertEqual(
            [(i.kind, i.day, i.number) for i in summary.items],
            [("invoice", self.invoice.invoice_date, "2026-0412"), ("day", self.day.date, "")],
        )
        self.assertFalse(summary.busy)
        self.assertEqual(self._status(self.day), "pending")

    def test_noemt_wat_het_teruglezen_open_had(self) -> None:
        self.plug.capabilities = Capabilities(
            daily_revenue_from_list=True, invoices=True, read_back=True
        )
        found = ReadbackState(open_count=3)
        found.gone.append(None)  # type: ignore[arg-type]
        with patch("orders.services.accounting_readback_notice.readback_state", return_value=found):
            summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertEqual((summary.readback_gone, summary.readback_open), (1, 3))
        self.assertTrue(summary.readback_any)

    def test_meldt_een_lopende_verzending(self) -> None:
        self._start_running()
        summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertTrue(summary.busy)

    def test_noemt_er_vijf_bij_naam_en_telt_de_rest(self) -> None:
        for days_ago in range(5, 11):
            self._row(days_ago=days_ago)
        summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertEqual((len(summary.items), len(summary.listed), summary.more), (8, 5, 3))

    def test_zonder_koppeling_niets(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).delete()
        self.assertIsNone(pending_summary(self.tenant))
