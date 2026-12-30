"""Formulierrijen omzetten naar ``PickupLocation.extra_open_days``.

Pure parser voor Instellingen > Afhaallocaties (docs/features/extra-openingsdag.md):
de bakker vult per extra dag een datum, een begintijd en een eindtijd in. Deze
module toetst de rijen en geeft het JSON-veld terug. Leest en schrijft niets.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from django.core.exceptions import ValidationError
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from orders.models.location import MAX_EXTRA_OPEN_DAYS

#: Zo lang blijft een extra dag uit het verleden bewaard (mails over oude orders).
PAST_DAYS_KEPT = 60
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d")


@dataclass(frozen=True, slots=True)
class LocationDays:
    """Wat de parser van de locatie moet weten (ook voor een nog niet opgeslagen locatie)."""

    open_days: Sequence[int]
    available_from: date | None = None
    available_until: date | None = None
    existing: Mapping[str, Any] | None = None


def parse_extra_open_days(
    dates: Sequence[str],
    starts: Sequence[str],
    ends: Sequence[str],
    *,
    today: date,
    location: LocationDays,
) -> dict[str, dict[str, str]]:
    """Toets de rijen en geef ``{"JJJJ-MM-DD": {"from": "HH:MM", "until": "HH:MM"}}`` terug.

    Contract: lege rijen tellen niet mee. Extra dagen uit de laatste
    ``PAST_DAYS_KEPT`` dagen die al op de locatie stonden blijven bewaard (mails over
    recente orders tonen er hun tijden mee); oudere vervallen. Het formulier toont en
    verstuurt verleden dagen niet, en ze tellen niet mee voor het maximum van
    ``MAX_EXTRA_OPEN_DAYS`` komende dagen. Elke fout is een hele zin voor de bakker.
    """
    # audit: geen gebruikersactie - pure parser, de view logt de locatiewijziging.
    if not (len(dates) == len(starts) == len(ends)):
        raise ValidationError(
            _("Vul bij elke extra dag een datum, een begintijd en een eindtijd in.")
        )
    bewaar_vanaf = today - timedelta(days=PAST_DAYS_KEPT)
    result = {
        key: dict(hours)
        for key, hours in (location.existing or {}).items()
        if bewaar_vanaf <= date.fromisoformat(key) < today
    }
    verleden = len(result)
    for raw_date, raw_start, raw_end in zip(dates, starts, ends, strict=True):
        if not (raw_date or raw_start or raw_end):
            continue
        day, start, end = _parse_row(raw_date, raw_start, raw_end)
        _check_day(day, today=today, location=location)
        if day.isoformat() in result:
            raise ValidationError(
                _("%(datum)s staat er twee keer bij de extra dagen.") % {"datum": f"{day:%d-%m-%Y}"}
            )
        result[day.isoformat()] = {"from": start, "until": end}
    if len(result) - verleden > MAX_EXTRA_OPEN_DAYS:
        raise ValidationError(
            _("Maximaal %(max)s extra open dagen per locatie.") % {"max": MAX_EXTRA_OPEN_DAYS}
        )
    return dict(sorted(result.items()))


def _parse_row(raw_date: str, raw_start: str, raw_end: str) -> tuple[date, str, str]:
    if not (raw_date and raw_start and raw_end):
        raise ValidationError(
            _("Vul bij elke extra dag een datum, een begintijd en een eindtijd in.")
        )
    try:
        day = date.fromisoformat(raw_date)
    except ValueError:
        raise ValidationError(_("Ongeldige datum bij de extra dagen.")) from None
    if not (_TIME.match(raw_start) and _TIME.match(raw_end)):
        raise ValidationError(
            _("Ongeldige tijd bij %(datum)s. Gebruik uren en minuten.")
            % {"datum": f"{day:%d-%m-%Y}"}
        )
    start, end = raw_start[:5], raw_end[:5]
    if start >= end:
        raise ValidationError(
            _("Bij %(datum)s moet de begintijd vóór de eindtijd liggen.")
            % {"datum": f"{day:%d-%m-%Y}"}
        )
    return day, start, end


def _check_day(day: date, *, today: date, location: LocationDays) -> None:
    if day < today:
        raise ValidationError(
            _("%(datum)s ligt in het verleden. Kies een datum in de toekomst.")
            % {"datum": f"{day:%d-%m-%Y}"}
        )
    if not location.open_days:
        raise ValidationError(_("Deze locatie is elke dag open; een extra dag is niet nodig."))
    if day.isoweekday() in location.open_days:
        raise ValidationError(
            _("Op %(dag)s is deze locatie al open.") % {"dag": date_format(day, "l")}
        )
    start, end = location.available_from, location.available_until
    if (start is not None and day < start) or (end is not None and day > end):
        raise ValidationError(
            _("%(datum)s valt buiten de periode van deze locatie.") % {"datum": f"{day:%d-%m-%Y}"}
        )
