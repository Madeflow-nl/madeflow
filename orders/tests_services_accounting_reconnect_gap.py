"""COMMIT_6k: na opnieuw koppelen wachten de dagen van tussendoor op de bakker (keuze 29 nov, 4a)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from alerts.models import Alert
from core.models import ActivityLog
from orders.models import AccountingConfig, AccountingDelivery, DailyRevenue
from orders.services.accounting_disconnect import disconnect
from orders.services.accounting_entries import record_entry
from orders.services.accounting_reconnect_gap import (
    ALERT_TYPE,
    GAP_KEY,
    choose_gap,
    gap_card,
    gap_days,
    mark_gap,
    waits_for_choice,
)
from orders.services.accounting_sync import sync_daily_revenue
from orders.services.exact_connect import begin_connection
from orders.services.providers.contract import Capabilities
from orders.tests_exact_fixtures import attach_token_chain
from orders.tests_services_accounting_disconnect import DisconnectBase

_ROWS = "orders.services.exact_connect.get_rows"
_DIVISION = [{"Code": 100200, "Description": "IJssalon Voorbeeld"}]


class GapBase(DisconnectBase):
    def _gap(self) -> DailyRevenue:
        """Ontkoppeld, een dag van tussendoor, en opnieuw gekoppeld met hetzelfde pakket."""
        disconnect(self.tenant, self.user)
        between = self._row(days_ago=2)
        record_entry(between)  # het nachtelijke vangnet zet hem op de lijst, ook ontkoppeld
        self._reconnect()
        creds = dict(self.config.credentials)
        self.config.books_from = self.config.list_from
        mark_gap(self.config, creds)
        self.config.credentials = creds
        self.config.save(update_fields=["credentials", "books_from"])
        return between

    def _sent(self, row: DailyRevenue) -> bool:
        return AccountingDelivery.objects.filter(entry__source=row.pk, state="started").exists()

    def _bell(self) -> int:
        return Alert.objects.filter(
            tenant=self.tenant, alert_type=ALERT_TYPE, is_read=False
        ).count()


class WachtOpDeBakkerTests(GapBase):
    def test_dag_van_tussendoor_gaat_niet_voor_de_keuze(self) -> None:
        between = self._gap()
        self.assertEqual(list(gap_days(self.config)), [between])
        self.assertEqual(self._bell(), 1)
        sync_daily_revenue(between, origin="night_run")
        self.assertFalse(self._sent(between))
        self.assertEqual(self._status(between), "pending")

    def test_een_dag_van_na_het_koppelen_gaat_gewoon(self) -> None:
        self._gap()
        today = self._row(days_ago=0)
        sync_daily_revenue(today, origin="night_run")
        self.assertEqual(self._status(today), "synced")

    def test_stuur_ze_laat_ze_gaan(self) -> None:
        between = self._gap()
        self.assertEqual(choose_gap(self.tenant, send=True, actor=self.user), 1)
        self.config.refresh_from_db()
        self.assertNotIn(GAP_KEY, self.config.credentials)
        self.assertEqual(self._bell(), 0)
        sync_daily_revenue(between, origin="night_run")
        self.assertEqual(self._status(between), "synced")
        log = ActivityLog.objects.get(tenant=self.tenant, action="accounting_reconnect_gap_chosen")
        self.assertEqual(log.changes, {"keuze": "sturen", "dagen": 1})

    def test_zelf_boeken_met_de_naam_en_nooit_versturen(self) -> None:
        between = self._gap()
        self.assertEqual(choose_gap(self.tenant, send=False, actor=self.user), 1)
        self.assertEqual(self._status(between), "self_booked")
        row = AccountingDelivery.objects.get(entry__source=between.pk, state="self_booked")
        self.assertEqual(row.actor_id, self.user.pk)
        self.assertIn("Bakker Een", row.reason)
        sync_daily_revenue(between, origin="night_run")
        self.assertFalse(self._sent(between))
        self.assertEqual(self._bell(), 0)

    def test_grens_geldt_op_boekdatum(self) -> None:
        between = self._gap()
        self.assertTrue(waits_for_choice(self.config, between))
        self.assertFalse(waits_for_choice(self.config, self._row(days_ago=0)))

    def test_kaart_noemt_aantal_en_bedrag(self) -> None:
        self._gap()
        card = gap_card(self.config)
        self.assertEqual((card["gap_count"], card["gap_more"]), (1, 0))
        self.assertEqual(card["gap_listed"][0]["amount"], Decimal("109.00"))
        choose_gap(self.tenant, send=True, actor=self.user)
        self.config.refresh_from_db()
        self.assertEqual(gap_card(self.config), {})

    def test_tweede_keuze_doet_niets(self) -> None:
        self._gap()
        choose_gap(self.tenant, send=True, actor=self.user)
        self.assertEqual(choose_gap(self.tenant, send=False, actor=self.user), 0)

    def test_zonder_dagen_van_tussendoor_geen_grens_en_geen_bel(self) -> None:
        disconnect(self.tenant, self.user)
        self._reconnect()
        creds = dict(self.config.credentials)
        mark_gap(self.config, creds)
        self.assertNotIn(GAP_KEY, creds)
        self.assertEqual(self._bell(), 0)

    def test_ontkoppelen_wist_de_grens(self) -> None:
        self._gap()
        disconnect(self.tenant, self.user)
        self.config.refresh_from_db()
        self.assertNotIn(GAP_KEY, self.config.credentials)


class ExactOpnieuwKoppelenTests(DisconnectBase):
    """Het echte koppelpad van Exact zet de grens, maar alleen na ontkoppelen."""

    def _config_off(self) -> AccountingConfig:
        self.plug.capabilities = Capabilities(
            daily_revenue_from_list=True, invoices=True, list_from_start=True
        )
        AccountingConfig.objects.filter(pk=self.config.pk).update(
            is_active=False, credentials={"division_bound": "100200"}, books_from=None
        )
        self.config.refresh_from_db()
        attach_token_chain(self.config)
        return self.config

    @patch(_ROWS, return_value=_DIVISION)
    def test_na_ontkoppelen_wacht_de_dag_van_tussendoor(self, rows: MagicMock) -> None:
        config = self._config_off()
        self.assertTrue(begin_connection(config, "100200"))
        self.assertEqual(config.credentials[GAP_KEY], self.today.isoformat())

    @patch(_ROWS, return_value=_DIVISION)
    def test_opnieuw_inloggen_terwijl_gekoppeld_zet_geen_grens(self, rows: MagicMock) -> None:
        attach_token_chain(self.config)
        self.config.credentials = {**(self.config.credentials or {}), "division": "100200"}
        self.assertEqual(self.config.books_from, self.today - timedelta(days=60))
        self.assertTrue(begin_connection(self.config, "100200"))
        self.assertNotIn(GAP_KEY, self.config.credentials)
