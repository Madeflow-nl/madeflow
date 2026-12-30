"""Wisselen van administratie of dagboek wordt geweigerd zodra er een poging is (ADR-0021 regel 4)."""

from __future__ import annotations

import copy
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError

from core.exceptions import AccountingSyncError
from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingDelivery, DailyRevenue
from orders.services import accounting_delivery_state as state
from orders.services.accounting_entries import record_entry
from orders.services.exact_connect import begin_connection, choose_division, force_division
from orders.services.providers import exact_setup
from orders.tests_exact_fixtures import SETUP, attach_token_chain, with_setup

_ROWS = "orders.services.exact_connect.get_rows"
START = date(2027, 2, 1)
EEN = [{"Code": 100200, "Description": "IJssalon Voorbeeld", "CustomerName": "Voorbeeld"}]
ANDER = [{"Code": 100300, "Description": "Bakkerij De Korenaar", "CustomerName": "Korenaar"}]
TWEE = [*EEN, *ANDER]


def attempt(tenant: Any, administration: str, journal: str = "91", day: int = 0) -> None:
    """Eén verzendpoging voor deze bakkerij naar deze plek."""
    row = DailyRevenue.objects.create(
        tenant=tenant,
        date=START + timedelta(days=day),
        total_incl_vat=Decimal("10.90"),
        ledger_vat_breakdown=[
            {"ledger_category": "8001", "rate": "0.0900", "base": "10.00", "amount": "0.90"}
        ],
        payment_breakdown=[{"method": "mollie", "amount": "10.90"}],
    )
    entry = record_entry(row).entry
    assert entry is not None
    AccountingDelivery.objects.create(
        tenant=tenant,
        entry=entry,
        provider="exact",
        administration=administration,
        journal=journal,
        state="started",
        origin="night_run",
    )


class MoveBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", list_from=START, books_from=START
        )
        attach_token_chain(self.config)
        with patch(_ROWS, return_value=TWEE):
            begin_connection(self.config, "100200")
        self.config.save()
        choose_division(self.config, "100200", actor=self.user)

    def _division(self) -> str:
        self.config.refresh_from_db()
        return str(self.config.credentials.get("division"))


class AdministrationTests(MoveBase):
    def test_zonder_poging_mag_een_andere_administratie(self) -> None:
        choose_division(self.config, "100300", actor=self.user)
        self.assertEqual(self._division(), "100300")

    def test_na_een_poging_wordt_een_andere_administratie_geweigerd(self) -> None:
        attempt(self.tenant, "100200")
        self.config.credentials["exact_setup"] = {"revenue_journal": "91"}
        self.config.save()
        with self.assertRaisesRegex(AccountingSyncError, "andere administratie"):
            choose_division(self.config, "100300", actor=self.user)
        self.assertEqual(self._division(), "100200")
        self.assertEqual(self.config.credentials["exact_setup"], {"revenue_journal": "91"})
        self.assertEqual(self.config.books_from, START)

    def test_dezelfde_administratie_opnieuw_kiezen_mag(self) -> None:
        attempt(self.tenant, "100200")
        choose_division(self.config, "100200", actor=self.user)
        self.assertEqual(self._division(), "100200")

    def test_ontkoppelen_en_opnieuw_koppelen_aan_dezelfde_mag(self) -> None:
        attempt(self.tenant, "100200")
        self.config.credentials = {}
        with patch(_ROWS, return_value=EEN):
            self.assertTrue(begin_connection(self.config, "100200"))
        self.assertEqual(self.config.credentials["division"], "100200")

    def test_na_ontkoppelen_binden_aan_een_andere_wordt_geweigerd(self) -> None:
        attempt(self.tenant, "100200")
        self.config.credentials = {}
        with patch(_ROWS, return_value=ANDER), self.assertRaises(AccountingSyncError):
            begin_connection(self.config, "100300")
        self.assertEqual(self.config.credentials["division"], "")
        self.assertNotIn("division_bound", self.config.credentials)

    def test_pogingen_van_een_andere_bakkerij_tellen_niet(self) -> None:
        other = Tenant.objects.create(name="Andere zaak", slug="andere-zaak")
        AccountingConfig.objects.create(tenant=other, provider="exact", list_from=START)
        attempt(other, "100200")
        choose_division(self.config, "100300", actor=self.user)
        self.assertEqual(self._division(), "100300")

    def test_gebonden_administratie_wint_van_de_laatste_poging(self) -> None:
        # Na het beheercommando: gebonden aan de nieuwe, de pogingen staan nog op de oude.
        attempt(self.tenant, "100200")
        self.assertEqual(
            state.administration_locked(self.tenant.pk, "exact", "100300", "100300"), ""
        )
        self.assertIn(
            "100300", state.administration_locked(self.tenant.pk, "exact", "100200", "100300")
        )


class JournalTests(MoveBase):
    def setUp(self) -> None:
        super().setUp()
        with_setup(self.config)

    def _save(self) -> None:
        exact_setup.save_setup(self.config, copy.deepcopy(SETUP))

    def test_zonder_poging_mag_het_dagboek_worden_opgeslagen(self) -> None:
        self._save()

    def test_een_ander_dagboek_wordt_geweigerd_na_een_poging(self) -> None:
        attempt(self.tenant, "100200", journal="92")
        with self.assertRaisesRegex(AccountingSyncError, "ander dagboek"):
            self._save()

    def test_hetzelfde_dagboek_opslaan_mag(self) -> None:
        attempt(self.tenant, "100200", journal="10")
        self._save()

    def test_een_poging_in_een_andere_administratie_legt_dit_dagboek_niet_vast(self) -> None:
        attempt(self.tenant, "100300", journal="92")
        self._save()


class PlaceTests(MoveBase):
    def test_laatste_plek_per_bakkerij_en_per_administratie(self) -> None:
        self.assertIsNone(state.last_place(self.tenant.pk, "exact"))
        attempt(self.tenant, "100200", journal="91")
        attempt(self.tenant, "100300", journal="92", day=1)
        self.assertEqual(state.last_place(self.tenant.pk, "exact"), ("100300", "92"))
        self.assertEqual(state.last_place(self.tenant.pk, "exact", "100200"), ("100200", "91"))
        self.assertEqual(state.journal_locked(self.tenant.pk, "exact", "100200", "91"), "")
        self.assertIn("91", state.journal_locked(self.tenant.pk, "exact", "100200", "95"))
        self.assertEqual(state.journal_locked(self.tenant.pk, "exact", "100400", "95"), "")


class ForceTests(MoveBase):
    def _run(self, *args: str) -> str:
        out = StringIO()
        call_command("boekhouding_administratie_wisselen", *args, stdout=out)
        return out.getvalue()

    def test_beheer_wisselt_toch_en_ziet_welke_regels_het_raakt(self) -> None:
        attempt(self.tenant, "100200")
        self.config.credentials["exact_setup"] = {"revenue_journal": "91"}
        self.config.save()
        source = DailyRevenue.objects.get(tenant=self.tenant).pk
        out = self._run(
            "--tenant", self.tenant.slug, "--administratie", "100300", "--naam", "Beheerder Een"
        )
        self.assertIn(str(source), out)
        self.assertEqual(self._division(), "100300")
        self.assertNotIn("exact_setup", self.config.credentials)
        # De ingangsdatum blijft en de startdatum volgt die.
        self.assertEqual((self.config.list_from, self.config.books_from), (START, START))
        self.assertEqual(state.moved_sources(self.tenant.pk, "exact", "100300", ""), [source])
        self.assertEqual(state.moved_sources(self.tenant.pk, "exact", "100200", "91"), [])
        self.assertEqual(state.moved_sources(self.tenant.pk, "exact", "100200", "95"), [source])
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="accounting_division_forced"
            ).exists()
        )
        # Daarna mag dezelfde nieuwe administratie gewoon opnieuw worden gekozen.
        choose_division(self.config, "100300", actor=self.user)

    def test_zonder_naam_of_met_een_onbekende_administratie_geweigerd(self) -> None:
        attempt(self.tenant, "100200")
        with self.assertRaises(AccountingSyncError):
            force_division(self.config, "100300", name=" ")
        with self.assertRaises(CommandError):
            self._run("--tenant", self.tenant.slug, "--administratie", "999", "--naam", "Een")
        with self.assertRaises(CommandError):
            self._run("--tenant", "bestaat-niet", "--administratie", "100300", "--naam", "Een")
        self.assertEqual(self._division(), "100200")

    def test_de_plek_van_de_exact_stekker(self) -> None:
        from orders.services.providers.exact_provider import ExactProvider

        self.assertEqual(ExactProvider().list_place(self.config), ("100200", ""))
        with_setup(self.config)
        self.assertEqual(ExactProvider().list_place(self.config), ("100200", "10"))
