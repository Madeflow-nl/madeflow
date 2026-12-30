"""Tests voor 0003_data_vacation_to_closure datamigratie.

Geen MIGRATE_FROM-framework (te complex voor de waarde). In plaats daarvan:
roept de migratie-functie direct aan op de echte apps en verifieert dat een
tenant in vakantiemodus precies één blokkerende Announcement krijgt, dat een
tenant zonder vakantie niets krijgt, en dat herdraaien geen duplicaat oplevert.
"""

from __future__ import annotations

import importlib
from datetime import date

from django.apps import apps

from announcements.models import Announcement
from core.models import Tenant
from core.test_base import MadeFlowTestCase

_migration = importlib.import_module("announcements.migrations.0003_data_vacation_to_closure")
vacation_to_closure = _migration.vacation_to_closure

START = date(2026, 7, 21)
END = date(2026, 8, 11)


class VacationToClosureMigrationTests(MadeFlowTestCase):
    def _closures(self) -> list[Announcement]:
        return list(Announcement.objects.filter(tenant=self.tenant, blocks_orders=True))

    def test_no_vacation_creates_nothing(self) -> None:
        # self.tenant heeft vacation_mode=False (default).
        vacation_to_closure(apps, None)

        self.assertEqual(len(self._closures()), 0)

    def test_vacation_with_message_creates_one_closure(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(
            vacation_mode=True,
            vacation_start=START,
            vacation_end=END,
            vacation_message="Wij zijn met zomervakantie en openen weer op 12 augustus.",
        )

        vacation_to_closure(apps, None)

        closures = self._closures()
        self.assertEqual(len(closures), 1)
        closure = closures[0]
        self.assertTrue(closure.blocks_orders)
        self.assertEqual(closure.start_date, START)
        self.assertEqual(closure.end_date, END)
        self.assertEqual(closure.title, "Vakantie")
        self.assertEqual(closure.body, "Wij zijn met zomervakantie en openen weer op 12 augustus.")
        self.assertTrue(closure.show_on_website)
        self.assertEqual(closure.pickup_locations.count(), 0)

    def test_vacation_without_message_is_silent(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(
            vacation_mode=True,
            vacation_start=START,
            vacation_end=END,
            vacation_message="",
        )

        vacation_to_closure(apps, None)

        closures = self._closures()
        self.assertEqual(len(closures), 1)
        closure = closures[0]
        self.assertFalse(closure.show_on_website)
        self.assertEqual(closure.body, "Wij zijn gesloten van 21-07-2026 tot en met 11-08-2026.")
        self.assertEqual(closure.title, "Vakantie")

    def test_vacation_mode_without_dates_is_skipped(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(
            vacation_mode=True,
            vacation_start=None,
            vacation_end=None,
            vacation_message="Iets",
        )

        vacation_to_closure(apps, None)

        self.assertEqual(len(self._closures()), 0)

    def test_running_twice_creates_no_duplicate(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(
            vacation_mode=True,
            vacation_start=START,
            vacation_end=END,
            vacation_message="Zomersluiting.",
        )

        vacation_to_closure(apps, None)
        vacation_to_closure(apps, None)

        self.assertEqual(len(self._closures()), 1)
