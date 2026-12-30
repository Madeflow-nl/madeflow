"""Tests voor de gedeelde periode-label-formattering (massabalans).

Eén bron voor scherm, export en archief: een hele maand -> 'Mei 2026', een heel kwartaal
-> 'Q2 2026 (apr - jun)', een vrij bereik -> het datumbereik in woorden.
"""

from __future__ import annotations

from datetime import date

from django.test import SimpleTestCase

from sourcing.services.massabalans_periode import periode_bereik, periode_label, periode_titel


class PeriodeLabelTests(SimpleTestCase):
    def test_hele_maand(self) -> None:
        self.assertEqual(periode_label(date(2026, 5, 1), date(2026, 5, 31)), "Mei 2026")

    def test_heel_kwartaal(self) -> None:
        self.assertEqual(periode_label(date(2026, 4, 1), date(2026, 6, 30)), "Q2 2026 (apr - jun)")

    def test_vrij_bereik_valt_terug_op_datumbereik(self) -> None:
        self.assertEqual(periode_label(date(2026, 5, 3), date(2026, 5, 10)), "3 mei - 10 mei 2026")


class PeriodeBereikTests(SimpleTestCase):
    def test_bereik_in_woorden(self) -> None:
        self.assertEqual(periode_bereik(date(2026, 5, 1), date(2026, 5, 31)), "1 mei - 31 mei 2026")


class PeriodeTitelTests(SimpleTestCase):
    def test_titel_combineert_label_en_bereik(self) -> None:
        self.assertEqual(
            periode_titel(date(2026, 5, 1), date(2026, 5, 31)),
            "Mei 2026 (1 mei - 31 mei 2026)",
        )
