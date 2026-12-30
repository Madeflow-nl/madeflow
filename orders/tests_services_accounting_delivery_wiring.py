"""De verzenddeur aangesloten: nachtrun, knop, opslaan van de inrichting en het herkanscommando."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.urls import reverse
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.management.commands.generate_daily_revenue import Command as NightRun
from orders.models import AccountingConfig, AccountingDelivery, DailyRevenue
from orders.services.accounting_catch_up import sync_waiting
from orders.services.accounting_entries import record_entry
from orders.services.accounting_sync import retry_failed_syncs, sends_from_list, sync_daily_revenue
from orders.services.providers import registry
from orders.services.providers.contract import Capabilities, DeliveryNotSent, DeliveryRefused
from orders.tests_services_accounting_delivery import FakePlug

LINES = [{"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}]
OLD_PATH = "orders.services.accounting_sync._sync_old_branch"
BELL = "orders.services.accounting_sync._notify_daily_revenue_sync_alert"


class ListPlug(FakePlug):
    """Nepstekker die zich aanmeldt voor versturen vanaf de lijst."""

    name = "exact"
    capabilities = Capabilities(daily_revenue_from_list=True)


class WiringBase(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.today = timezone.localdate()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        start = self.today - timedelta(days=60)
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, list_from=start, books_from=start
        )
        self.plug = ListPlug()
        registered = patch.dict(registry._PROVIDERS, {"exact": self.plug})
        registered.start()
        self.addCleanup(registered.stop)

    def _row(self, days_ago: int = 3) -> DailyRevenue:
        return DailyRevenue.objects.create(
            tenant=self.tenant,
            date=self.today - timedelta(days=days_ago),
            total_incl_vat=Decimal("109.00"),
            ledger_vat_breakdown=LINES,
            payment_breakdown=[{"method": "mollie", "amount": "109.00"}],
        )

    def _refused(self, days_ago: int = 3) -> DailyRevenue:
        row = self._row(days_ago)
        self.plug.post_error = DeliveryRefused("Periode afgesloten")
        sync_daily_revenue(row)
        self.plug.post_error = None
        return row

    def _status(self, row: DailyRevenue) -> str:
        row.refresh_from_db()
        return str(row.accounting_sync_status)


class SyncDailyRevenueTests(WiringBase):
    def test_aangemeld_pakket_gaat_door_de_deur_en_de_oude_tak_staat_uit(self) -> None:
        self.assertTrue(sends_from_list(self.config))
        row = self._row()
        with patch(OLD_PATH) as old:
            sync_daily_revenue(row, origin="button", actor=self.user)
        old.assert_not_called()
        self.assertEqual(self._status(row), "synced")
        started = AccountingDelivery.objects.get(entry__source=row.pk, state="started")
        self.assertEqual((started.origin, started.actor_id), ("button", self.user.pk))

    def test_niet_aangemeld_pakket_houdt_de_oude_tak(self) -> None:
        self.plug.capabilities = Capabilities()
        self.assertFalse(sends_from_list(self.config))
        self.assertFalse(sends_from_list(None))

    @patch(BELL)
    def test_onverwachte_fout_in_de_deur_laat_niets_als_mislukt_of_geboekt_tellen(
        self, bell: MagicMock
    ) -> None:
        row = self._row()
        door = "orders.services.accounting_delivery.deliver_daily_revenue"
        with (
            patch(door, side_effect=RuntimeError("stuk")),
            patch.object(DailyRevenue, "mark_sync_failed") as gave_up,
        ):
            sync_daily_revenue(row)
        gave_up.assert_not_called()
        self.assertEqual(self._status(row), "pending")
        bell.assert_not_called()

    @patch(BELL)
    def test_niet_aangekomen_zet_de_bel(self, bell: MagicMock) -> None:
        row = self._refused()
        self.assertEqual(self._status(row), "failed")
        bell.assert_called_once_with(self.tenant)


class NightRunTests(WiringBase):
    def _night(self) -> None:
        NightRun()._sync_pending(self.tenant, dry_run=False)

    def test_nachtrun_kiest_uit_de_lijst_zonder_weigeringen(self) -> None:
        fresh, failed = self._row(), self._row(4)
        self.plug.post_error = DeliveryNotSent("limiet")
        sync_daily_revenue(failed)
        self.plug.post_error = None
        refused = self._refused(5)
        # In de nachtketen heeft het vangnet elke rij al een regel gegeven.
        record_entry(fresh)
        self._night()
        self.assertEqual(
            [self._status(r) for r in (fresh, failed, refused)], ["synced", "synced", "failed"]
        )

    def test_wekelijks_verstuurt_toch_elke_nacht_en_handmatig_niet(self) -> None:
        row = self._row()
        record_entry(row)
        self.config.sync_frequency = "off"
        self.config.save(update_fields=["sync_frequency"])
        self._night()
        self.assertEqual(self._status(row), "pending")
        self.config.sync_frequency = "monthly"
        self.config.save(update_fields=["sync_frequency"])
        self._night()
        self.assertEqual(self._status(row), "synced")


class ButtonTests(WiringBase):
    @patch(
        "orders.services.daily_revenue_payment_sync.retry_daily_revenue_payments", return_value=0
    )
    @patch("orders.services.daily_revenue.generate_daily_revenue_range")
    def test_knop_draait_het_vangnet_en_verstuurt_binnen_de_periode_met_weigeringen(
        self, _generate: MagicMock, _payments: MagicMock
    ) -> None:
        fresh = self._row(2)
        refused = self._refused(3)
        outside = self._row(40)
        period: tuple[date, date] = (self.today - timedelta(days=7), self.today)
        with patch("orders.views.reports_accounting._get_date_range", return_value=period):
            response = self.client.post(reverse("orders:reports_sync"), {"period": "week"})
        expected = {"total": 2, "synced": 2, "failed": 0, "payments_failed": 0}
        self.assertEqual(response.json()["dr_stats"], expected)
        self.assertEqual(
            [self._status(r) for r in (fresh, refused, outside)], ["synced", "synced", "pending"]
        )
        self.assertTrue(
            AccountingDelivery.objects.filter(
                entry__source=fresh.pk, origin="button", actor=self.user
            ).exists()
        )


class CatchUpTests(WiringBase):
    def _waiting(self, **kwargs: Any) -> dict[str, int]:
        return sync_waiting(self.tenant, **kwargs)

    def test_na_het_opslaan_van_de_inrichting_ook_weigeringen(self) -> None:
        fresh, refused = self._row(), self._refused(4)
        stats = self._waiting(after_setup=True, actor=self.user)
        self.assertEqual(stats, {"offered": 2, "remaining": 0})
        self.assertEqual([self._status(r) for r in (fresh, refused)], ["synced", "synced"])
        self.assertTrue(AccountingDelivery.objects.filter(origin="setup").exists())

    def test_alleen_handmatig_verstuurt_niet_bij_het_opslaan_van_de_inrichting(self) -> None:
        row = self._row()
        self.config.sync_frequency = "off"
        self.config.save(update_fields=["sync_frequency"])
        self.assertEqual(self._waiting(after_setup=True), {"offered": 0, "remaining": 0})
        self.assertEqual(self._status(row), "pending")

    def test_het_commando_van_tien_uur_verstuurt_geen_dagomzet(self) -> None:
        row = self._row()
        retry_failed_syncs(self.tenant)
        self.assertEqual(self._waiting(), {"offered": 0, "remaining": 0})
        self.assertEqual(self._status(row), "pending")
        self.assertEqual(self.plug.calls, [])
