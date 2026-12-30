"""Ritme en eerste dag van een vaste bestelling als hele zin in de actieve taal (61T026).

Voor de activatiepagina na de eerste betaling. Hele zinnen per ritme, geen gelijmd label
(ADR-0016). Het NL-resultaat is bytegelijk aan het oude
``f"{build_schedule_overview(...).ritme_label}, voor het eerst op {format_date_nl(...)}."``.
Mails en het bewijs van de machtiging houden ``ritme_label`` en ``format_date_nl``.
"""

from __future__ import annotations

from datetime import date, timedelta

from django.utils.formats import date_format
from django.utils.translation import get_language, pgettext
from django.utils.translation import gettext as _

from recurring_orders.models import OrderSchedule
from recurring_orders.services.mandate_overview import format_date_nl

#: Datum voluit per taal; NL blijft `format_date_nl` ("vrijdag 4 september 2026").
_DATUM_FORMAAT = {"en": "l j F Y", "de": "l, j. F Y", "fr": "l j F Y"}
#: Een maandag; plus 0..6 dagen geeft de weekdagnaam in de actieve taal.
_MAANDAG = date(2024, 1, 1)


def _datum(value: date) -> str:
    formaat = _DATUM_FORMAAT.get((get_language() or "nl")[:2])
    return str(date_format(value, formaat)) if formaat else format_date_nl(value)


def _weekdagen(schedule: OrderSchedule) -> list[int]:
    """Zelfde keuze als ``mandate_overview._ritme_label``."""
    if schedule.frequency == "weekly" and schedule.next_run_date:
        return [schedule.next_run_date.weekday()]
    if schedule.frequency == "specific_weekdays" and schedule.weekday_mask:
        return [d for d in sorted(schedule.weekday_mask) if 0 <= d <= 6]
    return []


def _dagnamen(dagen: list[int]) -> str:
    namen = [str(date_format(_MAANDAG + timedelta(days=d), "l")) for d in dagen]
    if len(namen) == 1:
        return namen[0]
    return pgettext("opsomming", "%(reeks)s en %(laatste)s") % {
        "reeks": ", ".join(namen[:-1]),
        "laatste": namen[-1],
    }


def ritme_start_zin(schedule: OrderSchedule) -> str:
    """ "Elke vrijdag, voor het eerst op vrijdag 4 september 2026." in de actieve taal.

    Contract: alleen weergave; leest de herhaling, schrijft niets. Een herhaling zonder
    volgende datum geeft een lege zin (de oude code faalde daar).
    """
    if schedule.next_run_date is None:
        return ""
    datum = _datum(schedule.next_run_date)
    dagen = _weekdagen(schedule)
    if dagen:
        return _("Elke %(dagen)s, voor het eerst op %(datum)s.") % {
            "dagen": _dagnamen(dagen),
            "datum": datum,
        }
    # Wekelijks heeft altijd een volgende datum en valt dus hierboven onder "Elke ...".
    zinnen = {
        "biweekly": _("Tweewekelijks, voor het eerst op %(datum)s."),
        "monthly": _("Maandelijks, voor het eerst op %(datum)s."),
        "specific_weekdays": _("Op specifieke weekdagen, voor het eerst op %(datum)s."),
    }
    zin = zinnen.get(schedule.frequency, _("Op vast interval, voor het eerst op %(datum)s."))
    return zin % {"datum": datum}
