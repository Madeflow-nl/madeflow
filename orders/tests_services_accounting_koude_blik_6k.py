"""COMMIT_6l: de koude blik over 6j en 6k (keuze eigenaar 29 nov: 1a 2a 3a 4a)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, override_settings

from core.models import ActivityLog
from orders.models import AccountingConfig, AccountingDelivery, DailyRevenue
from orders.services import snelstart_coupling as sc
from orders.services.accounting_disconnect import disconnect, payment_items, pending_summary
from orders.services.accounting_entries import record_entry
from orders.services.accounting_list_report_delivery import delivery_lines
from orders.services.accounting_packages import package_overview
from orders.services.accounting_reconnect_gap import (
    GAP_KEY,
    SELF_KEY,
    choose_gap,
    close_gap_alert,
    gap_days,
    late_self_book,
    mark_gap,
    reconnecting,
)
from orders.services.accounting_sync import sync_daily_revenue
from orders.tests_services_accounting_reconnect_gap import GapBase
from orders.tests_services_snelstart_coupling import _FETCH, _META
from orders.views.accounting_oauth import _complete_moneybird

_MB_DAY = "orders.services.providers.moneybird.push_daily_revenue"
_OAUTH = "orders.views.accounting_oauth"


class LateGapBase(GapBase):
    def _late(self, days_ago: int = 1) -> DailyRevenue:
        # Vers uit de database, zoals de nachtrun hem leest: niet via self.tenant, waarop de
        # koppeling van vóór de keuze nog in het geheugen staat.
        return DailyRevenue.objects.get(pk=self._row(days_ago=days_ago).pk)


class LateDagNaZelfTests(LateGapBase):
    """1a: "zelf" geldt ook voor een dag van tussendoor die pas na de keuze ontstaat."""

    def test_een_late_dag_wordt_ook_zelf_boeken_met_de_naam(self) -> None:
        self._gap()
        choose_gap(self.tenant, send=False, actor=self.user)
        late = self._late()  # de nachtrun van 22:30, na de klik
        record_entry(late)
        sync_daily_revenue(late, origin="night_run")
        self.assertFalse(self._sent(late))
        self.assertEqual(self._status(late), "self_booked")
        row = AccountingDelivery.objects.get(entry__source=late.pk, state="self_booked")
        self.assertEqual(row.actor_id, self.user.pk)
        self.assertIn("Bakker Een", row.reason)

    def test_na_stuur_ze_gaat_een_late_dag_gewoon(self) -> None:
        self._gap()
        choose_gap(self.tenant, send=True, actor=self.user)
        late = self._late()
        sync_daily_revenue(late, origin="night_run")
        self.assertEqual(self._status(late), "synced")

    def test_de_dag_van_het_koppelen_zelf_gaat_gewoon(self) -> None:
        self._gap()
        choose_gap(self.tenant, send=False, actor=self.user)
        today = self._late(days_ago=0)
        self.assertFalse(late_self_book(self.config, today))
        sync_daily_revenue(today, origin="night_run")
        self.assertEqual(self._status(today), "synced")

    def test_al_geboekt_valt_er_niet_onder(self) -> None:
        self._gap()
        choose_gap(self.tenant, send=False, actor=self.user)
        self.config.refresh_from_db()
        late = self._row(days_ago=1)
        late.accounting_external_id = "ex-9"
        self.assertFalse(late_self_book(self.config, late))

    def test_een_nieuwe_grens_wist_de_oude_keuze(self) -> None:
        self._gap()
        choose_gap(self.tenant, send=False, actor=self.user)
        self.config.refresh_from_db()
        creds = dict(self.config.credentials)
        self.assertIn(SELF_KEY, creds)
        self._row(days_ago=1)
        mark_gap(self.config, creds)
        self.assertNotIn(SELF_KEY, creds)


class OpnieuwAanzettenTests(LateGapBase):
    """2a: Moneybird en SnelStart zetten de grens ook, maar alleen na ontkoppelen."""

    def _off(self) -> DailyRevenue:
        disconnect(self.tenant, self.user)
        self.config.refresh_from_db()
        return self._row(days_ago=2)

    def test_na_ontkoppelen_wel(self) -> None:
        self._off()
        self.assertTrue(reconnecting(self.config))

    def test_niet_als_hij_aan_staat_of_nog_sleutels_heeft(self) -> None:
        self.assertFalse(reconnecting(self.config))
        self._off()
        self.config.credentials = {"token": "verlopen"}
        self.assertFalse(reconnecting(self.config))
        self.assertTrue(reconnecting(self.config, ("token",)))

    def test_niet_als_hij_aan_staat_zonder_sleutels(self) -> None:
        self.config.credentials = {}
        self.assertTrue(self.config.is_active)
        self.assertFalse(reconnecting(self.config))

    def test_een_boekingenlijst_telt_als_eerder_gekoppeld(self) -> None:
        DailyRevenue.objects.filter(tenant=self.tenant).update(accounting_sync_status="pending")
        AccountingConfig.objects.filter(pk=self.config.pk).update(is_active=False, credentials={})
        self.config.refresh_from_db()
        self.assertIsNotNone(self.config.list_from)
        self.assertTrue(reconnecting(self.config))

    def test_een_dag_van_voor_de_startdatum_telt_niet_mee(self) -> None:
        self._gap()
        self._row(days_ago=70)  # vóór de startdatum (60 dagen terug): buiten de koppeling
        self.assertEqual(gap_days(self.config).count(), 1)

    def test_niet_bij_de_eerste_koppeling(self) -> None:
        DailyRevenue.objects.filter(tenant=self.tenant).update(accounting_sync_status="pending")
        AccountingConfig.objects.filter(pk=self.config.pk).update(
            is_active=False, credentials={}, list_from=None, books_from=None
        )
        self.config.refresh_from_db()
        self.assertFalse(reconnecting(self.config))
        DailyRevenue.objects.filter(pk=self.day.pk).update(accounting_sync_status="synced")
        self.assertTrue(reconnecting(self.config))

    def _moneybird(self) -> None:
        token = MagicMock()
        token.json.return_value = {"access_token": "a", "refresh_token": "r", "expires_in": 60}
        admin = MagicMock()
        admin.json.return_value = [{"id": 7}]
        request = RequestFactory().get("/")
        request.user = self.user
        request.session = self.client.session
        request._messages = FallbackStorage(request)  # type: ignore[attr-defined]
        with (
            patch(f"{_OAUTH}.requests.post", return_value=token),
            patch(f"{_OAUTH}.requests.get", return_value=admin),
            patch(f"{_OAUTH}.fetch_moneybird_ledger_accounts", return_value=[]),
            patch("orders.services.providers.moneybird.fetch_financial_accounts"),
            patch(f"{_OAUTH}.register_moneybird_paid_webhook"),
        ):
            _complete_moneybird(request, self.tenant, "code", "settings")
        self.config.refresh_from_db()

    def test_moneybird_opnieuw_koppelen_laat_de_dagen_wachten(self) -> None:
        between = self._off()
        self._moneybird()
        self.assertTrue(self.config.is_active)
        self.assertEqual(self.config.credentials[GAP_KEY], self.today.isoformat())
        log = ActivityLog.objects.get(tenant=self.tenant, action="accounting_reconnect_gap_marked")
        self.assertEqual((log.actor_id, log.changes["dagen"]), (self.user.pk, 1))
        self.config.credentials["ledger_accounts_mapping"] = {"8001": "1"}
        self.config.save(update_fields=["credentials"])
        with patch(_MB_DAY, return_value="mb-1") as push:
            sync_daily_revenue(between)
            choose_gap(self.tenant, send=False, actor=self.user)
            sync_daily_revenue(between)
            late = self._late()
            sync_daily_revenue(late)
        push.assert_not_called()
        self.assertEqual(self._status(late), "self_booked")

    def test_moneybird_opnieuw_inloggen_terwijl_gekoppeld_zet_geen_grens(self) -> None:
        self._row(days_ago=2)
        AccountingConfig.objects.filter(pk=self.config.pk).update(provider="moneybird")
        self._moneybird()
        self.assertNotIn(GAP_KEY, self.config.credentials)

    @override_settings(SNELSTART_PRIMARY_KEY="pk-platform")
    @patch(_FETCH, return_value=_META)
    def test_snelstart_opnieuw_koppelen_laat_de_dagen_wachten(self, _fetch: Any) -> None:
        self._off()
        self.config.credentials = {sc.COUPLED_KEY: "n1"}
        self.config.save(update_fields=["credentials"])
        sc.connect_with_key(self.config, "sleutel", actor=self.user)
        self.config.refresh_from_db()
        self.assertIn(GAP_KEY, self.config.credentials)

    @override_settings(SNELSTART_PRIMARY_KEY="pk-platform")
    @patch(_FETCH, return_value=_META)
    def test_snelstart_eerste_koppeling_zet_geen_grens(self, _fetch: Any) -> None:
        self._row(days_ago=2)
        DailyRevenue.objects.filter(tenant=self.tenant).update(accounting_sync_status="pending")
        AccountingConfig.objects.filter(pk=self.config.pk).update(
            is_active=False, credentials={}, list_from=None, books_from=None
        )
        self.config.refresh_from_db()
        sc.connect_with_key(self.config, "sleutel", actor=self.user)
        self.config.refresh_from_db()
        self.assertNotIn(GAP_KEY, self.config.credentials)


class BetalingenZichtbaarTests(GapBase):
    """3a: de mislukte betaalregistraties staan in de bevestiging en op de controlepagina."""

    def _failed(self) -> None:
        self.invoice.accounting_payment_status = "failed"
        self.invoice.save(update_fields=["accounting_payment_status"])
        DailyRevenue.objects.filter(pk=self.day.pk).update(
            accounting_payment_status="failed_permanent"
        )

    def test_de_bevestiging_noemt_ze(self) -> None:
        self._failed()
        summary = pending_summary(self.tenant)
        assert summary is not None
        kinds = {(item.kind, item.number) for item in summary.items}
        self.assertIn(("payment_invoice", self.invoice.invoice_number), kinds)
        self.assertIn(("payment_day", ""), kinds)

    def test_na_ontkoppelen_staan_ze_onder_zelf_boeken(self) -> None:
        self._failed()
        disconnect(self.tenant, self.user)
        kinds = [item.kind for item in package_overview(self.tenant).self_booked]
        self.assertEqual((kinds.count("payment_invoice"), kinds.count("payment_day")), (1, 1))

    def test_alleen_de_gevraagde_status(self) -> None:
        self._failed()
        self.assertEqual(payment_items(self.tenant, ("self_booked",)), [])


class KleineBeloftesTests(GapBase):
    """4a: nachtmail, bel, activiteitenlog en de tekst na "Stuur ze"."""

    def test_nachtmail_zegt_wacht_op_de_bakker(self) -> None:
        between = self._gap()
        lines = delivery_lines(self.tenant, self.config)
        self.assertIn("1 dagen van tussendoor wachten op de bakker (opnieuw gekoppeld).", lines)
        self.assertFalse(any(f"Dagomzet {between.pk} " in line for line in lines))

    def test_ontkoppelen_sluit_de_bel(self) -> None:
        self._gap()
        self.assertEqual(self._bell(), 1)
        counts = disconnect(self.tenant, self.user)
        self.assertEqual(self._bell(), 0)
        self.assertGreaterEqual(counts["meldingen_gesloten"], 1)
        self.assertEqual(close_gap_alert(self.tenant), 0)

    def test_de_grens_staat_met_de_naam_in_het_log(self) -> None:
        disconnect(self.tenant, self.user)
        self._row(days_ago=2)
        self._reconnect()
        mark_gap(self.config, dict(self.config.credentials), actor=self.user)
        log = ActivityLog.objects.get(tenant=self.tenant, action="accounting_reconnect_gap_marked")
        self.assertEqual(log.actor_id, self.user.pk)
