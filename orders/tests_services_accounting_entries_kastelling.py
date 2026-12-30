"""Een kastelling als boekingsregel (PLAN_KASLADES 6b)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from core.test_base import MadeFlowTestCase
from kassa.models import Kaslade
from kassa.tests_kastelling_model import TELMOMENT, maak_telling
from orders.models import AccountingConfig, AccountingEntry
from orders.services import accounting_entries as entries
from orders.services.accounting_entries_kastelling import (
    kastelling_entries,
    record_kastelling_entry,
)


class RecordKastellingEntryTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            list_from=date(2026, 7, 1),
            tellingen_vanaf=TELMOMENT - timedelta(days=1),
        )

    def test_regel_met_afdracht_verschil_en_restbedrag(self) -> None:
        telling = maak_telling(self.tenant)
        result = record_kastelling_entry(telling)
        self.assertEqual(result.outcome, entries.CREATED)
        entry = AccountingEntry.objects.kastellingen().get()
        self.assertEqual((entry.source, entry.sequence), (telling.pk, 1))
        self.assertEqual(
            entry.content,
            {"kaslade": "", "afdracht": "500.00", "verschil": "-12.35", "restbedrag": "190.83"},
        )
        self.assertEqual(entry.booking_date, date(2026, 7, 7))
        self.assertEqual(record_kastelling_entry(telling).outcome, entries.UNCHANGED)
        self.assertEqual(list(kastelling_entries(self.tenant.pk, telling.pk)), [entry])
        self.assertFalse(AccountingEntry.objects.dagomzet().exists())

    def test_la_naast_de_standaardla_staat_in_de_regel(self) -> None:
        markt = Kaslade.objects.create(tenant=self.tenant, naam="Markt")
        telling = maak_telling(self.tenant)
        telling.kaslade = markt
        telling.save(update_fields=["kaslade"])
        record_kastelling_entry(telling)
        self.assertEqual(
            AccountingEntry.objects.kastellingen().get().content["kaslade"], str(markt.pk)
        )

    def test_oude_telling_niet_met_terugwerkende_kracht(self) -> None:
        """Keuze 3a: alleen tellingen vanaf het moment dat dit live ging."""
        self.config.tellingen_vanaf = TELMOMENT + timedelta(minutes=1)
        self.config.save(update_fields=["tellingen_vanaf"])
        self.assertEqual(
            record_kastelling_entry(maak_telling(self.tenant)).outcome, entries.OUT_OF_SCOPE
        )

    def test_zonder_lijst_of_zonder_iets_te_boeken_geen_regel(self) -> None:
        leeg = maak_telling(
            self.tenant, geteld_op=datetime(2026, 7, 8, 18, 0, tzinfo=TELMOMENT.tzinfo)
        )
        leeg.bankafdracht = Decimal("0")
        leeg.verschil = Decimal("0")
        leeg.save(update_fields=["bankafdracht", "verschil"])
        self.assertEqual(record_kastelling_entry(leeg).outcome, entries.OUT_OF_SCOPE)
        self.config.list_from = None
        self.config.save(update_fields=["list_from"])
        self.assertEqual(
            record_kastelling_entry(maak_telling(self.tenant)).outcome, entries.OUT_OF_SCOPE
        )
        self.assertFalse(AccountingEntry.objects.exists())
