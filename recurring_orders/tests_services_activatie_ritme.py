"""Ritme en eerste dag als hele zin in de actieve taal (ritme_start_zin, 61T026)."""

from __future__ import annotations

from datetime import date

from django.test import SimpleTestCase
from django.utils import translation

from recurring_orders.models import OrderSchedule
from recurring_orders.services.activatie_ritme import ritme_start_zin
from recurring_orders.services.mandate_overview import _ritme_label, format_date_nl

VRIJDAG = date(2026, 9, 4)


def _zin(taal: str, **velden: object) -> str:
    with translation.override(taal):
        return ritme_start_zin(OrderSchedule(next_run_date=VRIJDAG, **velden))


class RitmeStartZinTests(SimpleTestCase):
    def test_nl_gelijk_aan_het_oude_label_met_datum(self) -> None:
        for velden in (
            {"frequency": "weekly"},
            {"frequency": "specific_weekdays", "weekday_mask": [0, 2, 4]},
            {"frequency": "specific_weekdays", "weekday_mask": [5]},
            {"frequency": "specific_weekdays", "weekday_mask": []},
            {"frequency": "biweekly"},
            {"frequency": "monthly"},
            {"frequency": "custom_interval", "interval_days": 3},
        ):
            with self.subTest(velden=velden):
                schedule = OrderSchedule(next_run_date=VRIJDAG, **velden)
                oud = f"{_ritme_label(schedule)}, voor het eerst op {format_date_nl(VRIJDAG)}."
                self.assertEqual(_zin("nl", **velden), oud)

    def test_weekdagen_en_datum_in_drie_talen(self) -> None:
        self.assertEqual(
            _zin("en", frequency="weekly"),
            "Every Friday, starting Friday 4 September 2026.",
        )
        self.assertEqual(
            _zin("de", frequency="specific_weekdays", weekday_mask=[0, 2, 4]),
            "Jeden Montag, Mittwoch und Freitag, zum ersten Mal am Freitag, 4. September 2026.",
        )
        self.assertEqual(
            _zin("fr", frequency="monthly"),
            "Chaque mois, pour la première fois le vendredi 4 septembre 2026.",
        )

    def test_zonder_volgende_datum_geen_zin(self) -> None:
        with translation.override("en"):
            self.assertEqual(ritme_start_zin(OrderSchedule(frequency="weekly")), "")
