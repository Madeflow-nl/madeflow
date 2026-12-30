"""De ingangsdatum van de boekingenlijst volgt de startdatum van de koppeling (ADR-0021 regel 3)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import CommandError, call_command

from core.exceptions import AccountingSyncError
from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, DailyRevenue
from orders.services.accounting_entries import record_entry
from orders.services.accounting_scope import (
    check_books_from,
    force_start_date,
    list_follows_start,
    restore_books_from,
    set_books_from,
)
from orders.services.exact_connect import begin_connection
from orders.tests_exact_fixtures import attach_token_chain

JAN = date(2027, 1, 1)
FEB = date(2027, 2, 1)
_ROWS = "orders.services.exact_connect.get_rows"
_DIVISION = [{"Code": 100200, "Description": "IJssalon Voorbeeld"}]


class ListFollowsStartBase(MadeFlowTestCase):
    provider = "exact"

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider=self.provider, is_active=True
        )

    def _entry(self) -> None:
        assert self.config.list_from is not None
        row = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=self.config.list_from,
            total_incl_vat=Decimal("109.00"),
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}
            ],
            payment_breakdown=[{"method": "mollie", "amount": "109.00"}],
        )
        self.assertIsNotNone(record_entry(row).entry)


class StartDateSetsListTests(ListFollowsStartBase):
    def test_exact_volgt_moneybird_niet(self) -> None:
        self.assertTrue(list_follows_start(self.config))
        self.config.provider = "moneybird"
        self.assertFalse(list_follows_start(self.config))

    def test_startdatum_instellen_zet_ook_de_ingangsdatum(self) -> None:
        set_books_from(self.config, JAN, actor=self.user)
        self.config.refresh_from_db()
        self.assertEqual((self.config.books_from, self.config.list_from), (JAN, JAN))

    def test_zonder_regel_mag_de_datum_nog_verzet_worden(self) -> None:
        set_books_from(self.config, JAN, actor=self.user)
        set_books_from(self.config, FEB, actor=self.user)
        self.config.refresh_from_db()
        self.assertEqual((self.config.books_from, self.config.list_from), (FEB, FEB))

    def test_met_een_regel_gaat_dezelfde_datum_door_en_wordt_een_andere_geweigerd(self) -> None:
        set_books_from(self.config, JAN, actor=self.user)
        self._entry()
        set_books_from(self.config, JAN, actor=self.user)
        for value in (FEB, None):
            with self.subTest(value=value), self.assertRaises(AccountingSyncError) as ctx:
                check_books_from(self.config, value)
            self.assertIn("De startdatum ligt vast", str(ctx.exception))
        with self.assertRaises(AccountingSyncError):
            set_books_from(self.config, FEB, actor=self.user)
        self.config.refresh_from_db()
        self.assertEqual((self.config.books_from, self.config.list_from), (JAN, JAN))


class MoneybirdUnchangedTests(ListFollowsStartBase):
    provider = "moneybird"

    def test_startdatum_raakt_de_ingangsdatum_niet_en_blijft_te_verzetten(self) -> None:
        self.config.list_from = date(2026, 11, 24)
        self.config.save(update_fields=["list_from"])
        self._entry()
        set_books_from(self.config, JAN, actor=self.user)
        set_books_from(self.config, FEB, actor=self.user)
        self.config.refresh_from_db()
        self.assertEqual((self.config.books_from, self.config.list_from), (FEB, date(2026, 11, 24)))


class ReconnectTests(ListFollowsStartBase):
    @patch(_ROWS, return_value=_DIVISION)
    def test_opnieuw_koppelen_zet_de_startdatum_weer_gelijk_aan_de_ingangsdatum(
        self, rows: MagicMock
    ) -> None:
        attach_token_chain(self.config)
        set_books_from(self.config, JAN, actor=self.user)
        # Ontkoppelen wist de startdatum en de gegevens van de koppeling, nooit de ingangsdatum.
        self.config.books_from = None
        self.config.credentials = {"division_bound": "100200"}
        self.config.save()
        self.assertTrue(begin_connection(self.config, "100200"))
        self.assertEqual((self.config.books_from, self.config.list_from), (JAN, JAN))

    def test_zonder_ingangsdatum_blijft_de_startdatum_leeg(self) -> None:
        restore_books_from(self.config)
        self.assertIsNone(self.config.books_from)


class ForceStartDateTests(ListFollowsStartBase):
    def test_beheer_verzet_beide_data_ook_met_een_regel_en_het_wordt_gelogd(self) -> None:
        set_books_from(self.config, JAN, actor=self.user)
        self._entry()
        force_start_date(self.config, FEB)
        self.config.refresh_from_db()
        self.assertEqual((self.config.books_from, self.config.list_from), (FEB, FEB))
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="accounting_start_date_forced"
            ).exists()
        )

    def test_alleen_de_eerste_van_een_maand(self) -> None:
        with self.assertRaises(AccountingSyncError):
            force_start_date(self.config, date(2027, 2, 15))

    def test_commando_zet_de_data_en_weigert_een_onbekende_bakkerij(self) -> None:
        out = StringIO()
        call_command("boekhouding_startdatum", tenant=self.tenant.slug, vanaf=FEB, stdout=out)
        self.config.refresh_from_db()
        self.assertEqual(self.config.list_from, FEB)
        self.assertIn("2027-02-01", out.getvalue())
        with self.assertRaises(CommandError):
            call_command("boekhouding_startdatum", tenant="bestaat-niet", vanaf=FEB)
