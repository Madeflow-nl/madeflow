"""Tests: de lijst schrijft mee bij het versturen, en het vangnet vangt wat daar ontbrak."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import patch

from django.core import mail
from django.core.management import CommandError, call_command
from django.test import override_settings

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingDelivery, AccountingEntry, DailyRevenue
from orders.services import accounting_entries as entries
from orders.services.accounting_entries import capture_entries, start_list
from orders.services.accounting_sync import sync_daily_revenue

DAG = date(2026, 3, 15)
NA_CUTOVER = date(2026, 11, 2)
LINES = [{"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}]
MONEYBIRD = "orders.services.providers.moneybird.push_daily_revenue"


class _ListBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"ledger_accounts_mapping": {"8001": "1", "1300": "2"}},
            list_from=DAG,
        )

    def _row(self, **extra: Any) -> DailyRevenue:
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "date": DAG,
            "total_incl_vat": Decimal("109.00"),
            "ledger_vat_breakdown": LINES,
            "payment_breakdown": [{"method": "mollie", "amount": "109.00"}],
        }
        return DailyRevenue.objects.create(**(fields | extra))


class RecordOnSyncTests(_ListBase):
    def test_regel_staat_er_voor_het_versturen(self) -> None:
        row = self._row()

        def push(*args: Any) -> str:
            self.assertEqual(AccountingEntry.objects.filter(source=row.pk).count(), 1)
            return "ext-1"

        with patch(MONEYBIRD, side_effect=push) as mock_push:
            sync_daily_revenue(row)
        mock_push.assert_called_once()
        row.refresh_from_db()
        self.assertEqual(row.accounting_sync_status, "synced")

    def test_in_de_factuurtak_komt_de_regel_na_het_aanvullen_van_de_verdeling(self) -> None:
        self.config.list_from = NA_CUTOVER
        self.config.save()
        row = self._row(date=NA_CUTOVER, ledger_vat_breakdown=[])

        def fill(daily_revenue: DailyRevenue) -> bool:
            self.assertFalse(AccountingEntry.objects.exists())
            daily_revenue.ledger_vat_breakdown = LINES
            daily_revenue.save(update_fields=["ledger_vat_breakdown"])
            return True

        def push(*args: Any) -> str:
            self.assertEqual(len(AccountingEntry.objects.get().content["lines"]), 1)
            return "ext-2"

        with (
            patch(
                "orders.services.daily_revenue_correction.fill_missing_ledger_vat_breakdown",
                side_effect=fill,
            ),
            patch(
                "orders.services.providers.moneybird_daily_revenue.push_daily_revenue_external",
                side_effect=push,
            ) as mock_push,
            patch("orders.services.accounting_sent_vat.record_sent_vat"),
            patch("orders.services.daily_revenue_payment_sync.sync_daily_revenue_payments"),
        ):
            sync_daily_revenue(row)
        mock_push.assert_called_once()

    def test_fout_bij_vastleggen_wordt_gelogd_en_het_versturen_gaat_door(self) -> None:
        crash = self._row()
        cod = self._row(
            is_correction=True, payment_breakdown=[{"method": "tegoedbon", "amount": "109"}]
        )
        with (
            patch(MONEYBIRD, return_value="ext-3") as mock_push,
            self.assertLogs("orders.services.accounting_sync", level="ERROR") as logs,
        ):
            with patch.object(entries, "record_entry", side_effect=RuntimeError("stuk")):
                sync_daily_revenue(crash)
            sync_daily_revenue(cod)
        self.assertEqual(mock_push.call_count, 2)
        self.assertEqual(len(logs.records), 2)
        self.assertFalse(AccountingEntry.objects.exists())
        self.assertEqual(
            set(DailyRevenue.objects.values_list("accounting_sync_status", flat=True)), {"synced"}
        )


class CaptureEntriesTests(_ListBase):
    def test_vangnet_maakt_de_regel_die_bij_het_versturen_ontbrak(self) -> None:
        row = self._row()
        with (
            patch("orders.services.accounting_sync._record_list_entry"),
            patch(MONEYBIRD, return_value="ext-4"),
        ):
            sync_daily_revenue(row)
        self.assertFalse(AccountingEntry.objects.exists())
        result = capture_entries(self.tenant)
        self.assertEqual((result.active, result.rows, result.recorded), (True, 1, 1))
        self.assertEqual(capture_entries(self.tenant).recorded, 0)

    def test_boekdatum_telt_zonder_bovengrens(self) -> None:
        self._row(date=date(2026, 3, 14))
        late = self._row(date=date(2026, 3, 1), is_correction=True, booking_date=date(2027, 1, 5))
        self._row(date=date(2026, 3, 20), is_correction=True, booking_date=date(2026, 3, 10))
        result = capture_entries(self.tenant)
        self.assertEqual((result.rows, result.recorded), (1, 1))
        self.assertEqual(AccountingEntry.objects.get().source, late.pk)

    def test_regel_van_een_verdwenen_rij_wordt_ingetrokken_tenzij_er_een_poging_is(self) -> None:
        free, locked = self._row(), self._row(is_correction=True)
        capture_entries(self.tenant)
        AccountingDelivery.objects.create(
            tenant=self.tenant,
            entry=AccountingEntry.objects.get(source=locked.pk),
            provider="exact",
            state="started",
            origin="night_run",
        )
        DailyRevenue.objects.filter(pk__in=[free.pk, locked.pk]).delete()
        result = capture_entries(self.tenant)
        self.assertEqual(result.withdrawn, 1)
        self.assertEqual(result.problems, [(locked.pk, "gone_while_locked", "")])
        self.assertTrue(AccountingEntry.objects.get(source=free.pk, sequence=2).withdrawn)
        self.assertEqual(capture_entries(self.tenant).withdrawn, 0)

    def test_zonder_ingangsdatum_gebeurt_er_niets(self) -> None:
        self._row()
        AccountingConfig.objects.filter(pk=self.config.pk).update(list_from=None)
        result = capture_entries(self.tenant)
        self.assertEqual((result.active, result.rows), (False, 0))
        self.assertFalse(AccountingEntry.objects.exists())

    def test_vangnet_loopt_ook_als_de_koppeling_uit_staat(self) -> None:
        self._row()
        AccountingConfig.objects.filter(pk=self.config.pk).update(is_active=False)
        self.tenant.accounting_enabled = False
        self.tenant.save(update_fields=["accounting_enabled"])
        self.assertEqual(capture_entries(self.tenant).recorded, 1)

    def test_een_fout_bij_een_rij_stopt_de_rest_niet_en_komt_in_de_uitkomst(self) -> None:
        crash = self._row()
        cod = self._row(
            is_correction=True, payment_breakdown=[{"method": "tegoedbon", "amount": "109"}]
        )
        good = self._row(is_correction=True)
        real = entries.record_entry

        def flaky(row: DailyRevenue) -> entries.EntryResult:
            if row.pk == crash.pk:
                raise RuntimeError("stuk")
            return real(row)

        with (
            patch.object(entries, "record_entry", side_effect=flaky),
            self.assertLogs("orders.services.accounting_entries", level="ERROR"),
        ):
            result = capture_entries(self.tenant)
        self.assertEqual(result.recorded, 1)
        self.assertEqual(AccountingEntry.objects.get().source, good.pk)
        self.assertEqual(
            [(p[0], p[1]) for p in result.problems], [(crash.pk, "error"), (cod.pk, "error")]
        )


@override_settings(PLATFORM_DIGEST_EMAIL="beheer@example.com")
class NightRunTests(_ListBase):
    def _run(self) -> str:
        out = StringIO()
        call_command("generate_daily_revenue", "--tenant", self.tenant.slug, stdout=out)
        return out.getvalue()

    def test_vangnet_loopt_in_de_nachtrun_voor_het_versturen(self) -> None:
        row = self._row(accounting_sync_status="synced", accounting_external_id="x")

        def check(*args: Any) -> None:
            self.assertTrue(AccountingEntry.objects.filter(source=row.pk).exists())

        target = "orders.management.commands.generate_daily_revenue.Command._sync_pending"
        with patch(target, side_effect=check) as mock_sync:
            output = self._run()
        mock_sync.assert_called_once()
        self.assertIn("boekingenlijst 1 vastgelegd, 0 ingetrokken, 0 met een probleem", output)

    def test_falend_vangnet_houdt_het_versturen_niet_tegen(self) -> None:
        self._row(accounting_sync_status="synced", accounting_external_id="x")
        target = "orders.management.commands.generate_daily_revenue.Command._sync_pending"
        with (
            patch.object(entries, "capture_entries", side_effect=RuntimeError("stuk")),
            patch(target) as mock_sync,
            self.assertLogs("orders.management.commands.generate_daily_revenue", level="ERROR"),
        ):
            self._run()
        mock_sync.assert_called_once()
        self.assertIn("Het vangnet zelf is mislukt", str(mail.outbox[0].body))


class StartListTests(_ListBase):
    def test_zet_de_ingangsdatum_en_legt_dat_vast(self) -> None:
        call_command(
            "boekingenlijst_start",
            "--tenant",
            self.tenant.slug,
            "--vanaf",
            "2026-12-01",
            stdout=StringIO(),
        )
        self.config.refresh_from_db()
        self.assertEqual(self.config.list_from, date(2026, 12, 1))
        self.assertTrue(ActivityLog.objects.filter(action="accounting_list_started").exists())

    def test_weigert_zodra_er_een_regel_is(self) -> None:
        self._row()
        capture_entries(self.tenant)
        with self.assertRaises(entries.ListStartRefused):
            start_list(self.tenant, date(2026, 1, 1))
        with self.assertRaises(CommandError):
            call_command(
                "boekingenlijst_start", "--tenant", self.tenant.slug, "--vanaf", "2026-01-01"
            )
        self.config.refresh_from_db()
        self.assertEqual(self.config.list_from, DAG)

    def test_weigert_zonder_instelling_of_bij_onbekende_bakkerij(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).delete()
        with self.assertRaises(entries.ListStartRefused):
            start_list(self.tenant, DAG)
        with self.assertRaises(CommandError):
            call_command(
                "boekingenlijst_start", "--tenant", "bestaat-niet", "--vanaf", "2026-01-01"
            )
