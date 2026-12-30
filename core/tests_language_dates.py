"""Datum met maandnaam in de notatie van de taal (fix 76T018): DE met komma en punt.

Fix 76T020: EN en FR zonder voorloopnul, NL ongewijzigd.
"""

from __future__ import annotations

from datetime import date, datetime

from django.template import Context, Template
from django.test import SimpleTestCase
from django.utils import translation

from core.language_dates import taaldatum, taalformaat

DONDERDAG = date(2026, 5, 7)


class TaalformaatTests(SimpleTestCase):
    def test_duits_met_komma_en_punt(self) -> None:
        for nl, de in (
            ("l j F", "l, j. F"),
            ("l j F Y", "l, j. F Y"),
            ("j F Y", "j. F Y"),
            ("j F", "j. F"),
            ("l d F", "l, j. F"),
            ("l d F, H:i", "l, j. F, H:i"),
            ("D j b", "D j. M"),
        ):
            with self.subTest(nl=nl):
                self.assertEqual(taalformaat(nl, "de"), de)

    def test_nederlands_ongewijzigd(self) -> None:
        for formaat in ("l j F", "j F Y", "l d F", "l d F Y", "l d F, H:i", "D j b"):
            with self.subTest(formaat=formaat):
                self.assertEqual(taalformaat(formaat, "nl"), formaat)

    def test_engels_en_frans_zonder_voorloopnul(self) -> None:
        for taal in ("en", "fr"):
            for nl, uit in (
                ("l d F", "l j F"),
                ("l d F Y", "l j F Y"),
                ("l d F, H:i", "l j F, H:i"),
                ("l j F", "l j F"),
                ("j F Y", "j F Y"),
                ("D j b", "D j b"),
                ("d-m-Y", "d-m-Y"),  # cijferdatum houdt zijn nul
            ):
                with self.subTest(taal=taal, nl=nl):
                    self.assertEqual(taalformaat(nl, taal), uit)

    def test_datum_per_taal(self) -> None:
        verwacht = {
            "nl": ("donderdag 7 mei", "7 mei 2026"),
            "en": ("Thursday 7 May", "7 May 2026"),
            "de": ("Donnerstag, 7. Mai", "7. Mai 2026"),
            "fr": ("jeudi 7 mai", "7 mai 2026"),
        }
        for taal, (dag, jaar) in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(taaldatum(DONDERDAG, "l j F"), dag)
                self.assertEqual(taaldatum(DONDERDAG, "j F Y"), jaar)

    def test_filter_volgt_actieve_taal_en_blijft_leeg_bij_niets(self) -> None:
        sjabloon = Template(
            '{% load core_tags %}{{ d|taaldatum:"l d F, H:i" }}|{{ leeg|taaldatum:"l j F" }}'
        )
        moment = datetime(2026, 5, 7, 18, 0)
        with translation.override("de"):
            self.assertEqual(
                sjabloon.render(Context({"d": moment, "leeg": None})), "Donnerstag, 7. Mai, 18:00|"
            )
        with translation.override("nl"):
            self.assertEqual(
                sjabloon.render(Context({"d": moment, "leeg": ""})), "donderdag 07 mei, 18:00|"
            )
        for taal, verwacht in (("en", "Thursday 7 May, 18:00|"), ("fr", "jeudi 7 mai, 18:00|")):
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(sjabloon.render(Context({"d": moment, "leeg": ""})), verwacht)
