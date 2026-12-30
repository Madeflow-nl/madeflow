"""Tests voor config_warnings (orders/services/slot_warnings.py).

Pure functie, geen DB: PickupSlot/PickupLocation worden als niet-opgeslagen
instances gebruikt, dus SimpleTestCase volstaat.
"""

from __future__ import annotations

from datetime import time
from typing import Any

from django.test import SimpleTestCase

from orders.models import PickupLocation, PickupSlot
from orders.services.slot_warnings import config_warnings


def _open(from_: str, until: str) -> dict[str, Any]:
    return {"open": True, "from": from_, "until": until}


_CLOSED = {"open": False, "from": "", "until": ""}


def _slot(weekday: int, start: time, end: time) -> PickupSlot:
    return PickupSlot(weekday=weekday, start_time=start, end_time=end)


class ConfigWarningsTests(SimpleTestCase):
    location = PickupLocation(name="Winkel A")

    def test_open_day_without_blocks_warns(self) -> None:
        schedule = {"1": _open("08:00", "12:00")}
        warnings = config_warnings(self.location, schedule, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("maandag", warnings[0])
        self.assertIn("geen blokken", warnings[0])

    def test_block_before_opening_warns(self) -> None:
        schedule = {"1": _open("08:00", "12:00")}
        slots = [_slot(1, time(7, 0), time(8, 0))]
        warnings = config_warnings(self.location, schedule, slots)
        self.assertEqual(len(warnings), 1)
        self.assertIn("buiten de openingstijden", warnings[0])

    def test_block_after_closing_warns(self) -> None:
        schedule = {"1": _open("08:00", "12:00")}
        slots = [_slot(1, time(11, 0), time(13, 0))]
        warnings = config_warnings(self.location, schedule, slots)
        self.assertEqual(len(warnings), 1)
        self.assertIn("buiten de openingstijden", warnings[0])

    def test_correct_config_no_warning(self) -> None:
        schedule = {"1": _open("08:00", "12:00")}
        slots = [_slot(1, time(8, 0), time(9, 0)), _slot(1, time(9, 0), time(10, 0))]
        self.assertEqual(config_warnings(self.location, schedule, slots), [])

    def test_closed_day_without_blocks_no_warning(self) -> None:
        schedule = {"1": _CLOSED, "2": _CLOSED}
        self.assertEqual(config_warnings(self.location, schedule, []), [])

    def test_messy_input_does_not_raise(self) -> None:
        # Open dag zonder geldige tijden + een blok: geen crash, geen tijd-vergelijking.
        schedule = {"1": {"open": True, "from": "", "until": ""}}
        slots = [_slot(1, time(8, 0), time(9, 0))]
        result = config_warnings(self.location, schedule, slots)
        self.assertIsInstance(result, list)
