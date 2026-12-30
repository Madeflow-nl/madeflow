"""Weekdagnamen in de taal van de medewerker voor de instellingen van de bereidingsdagen.

``Weekdag`` blijft de Nederlandse bron (maandag is 0); alleen de weergave volgt de actieve taal.
In het Nederlands zijn de namen kleine letters ("maandag"), zoals ze er altijd stonden.
"""

from __future__ import annotations

from datetime import date, timedelta

from django.utils.formats import date_format

from production.models import Weekdag

_MAANDAG = date(2024, 1, 1)  # een maandag


def weekdag_naam(waarde: int) -> str:
    """Naam van de weekdag (maandag = 0) in de actieve taal."""
    return date_format(_MAANDAG + timedelta(days=int(waarde)), "l")


def weekdag_kort(waarde: int) -> str:
    """Afkorting van de weekdag (maandag = 0) in de actieve taal: ma, Mon, Mo, lun."""
    return date_format(_MAANDAG + timedelta(days=int(waarde)), "D")


def weekdag_keuzes() -> list[tuple[int, str]]:
    """``Weekdag.choices`` met namen in de actieve taal."""
    return [(waarde, weekdag_naam(waarde)) for waarde, _label in Weekdag.choices]
