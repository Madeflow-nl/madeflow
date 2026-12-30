"""
Open/dicht-helper voor de vraagvoorspeller (hergebruikt bestaande bronnen).

Waarheids-contract: deze helper implementeert de open/dicht-logica NIET opnieuw,
maar bevraagt de bestaande bronnen: ``PickupLocation.open_days`` (het reguliere
weekritme, ISO-weekdagen, leeg=alle dagen), de extra open dagen van een locatie
(``extra_days_between``) en ``blocked_dates_for`` (single source of
truth voor tenant-brede sluitingen, incl. bakkersvakantie). Effect voor de baseline
(COMMIT_8): dichte dagen tellen niet mee in de gemiddeldes en krijgen voorspelling 0.

Multi-locatie: een tenant kan meerdere actieve locaties met eigen ``open_days`` hebben.
Regel: de bakkerij is op weekdag W open als er geen open_days-restrictie is (een locatie
met lege open_days, of geen actieve locaties) OF minstens één actieve locatie op W open
is. Zo zet een locatie-specifieke sluiting de hele bakkerij niet dicht.
"""

from __future__ import annotations

from datetime import date, timedelta

from announcements.services import blocked_dates_for
from core.models import Tenant
from orders.models.location import PickupLocation


def is_open(tenant: Tenant, day: date) -> bool:
    """Was/is de bakkerij open op deze dag? Tenant-gescoopt."""
    if day in blocked_dates_for(tenant, start=day, end=day):
        return False
    open_weekdays = _open_weekdays(tenant)
    if open_weekdays is None or day.isoweekday() in open_weekdays:
        return True
    return day in _extra_open_dates(tenant, day, day)


def closed_dates(tenant: Tenant, start: date, end: date) -> set[date]:
    """Alle dichte dagen in [start, end] (inclusief). Tenant-gescoopt."""
    blocked = blocked_dates_for(tenant, start=start, end=end)
    open_weekdays = _open_weekdays(tenant)
    extra = _extra_open_dates(tenant, start, end) if open_weekdays is not None else set()
    gesloten: set[date] = set()
    day = start
    while day <= end:
        weekdag_dicht = (
            open_weekdays is not None and day.isoweekday() not in open_weekdays and day not in extra
        )
        if day in blocked or weekdag_dicht:
            gesloten.add(day)
        day += timedelta(days=1)
    return gesloten


def _extra_open_dates(tenant: Tenant, start: date, end: date) -> set[date]:
    """Extra open dagen van actieve locaties in [start, end] (extra-openingsdag.md).

    Een extra dag maakt een weekdag die anders dicht is open; een sluiting wint
    (die toets staat bij de aanroepers, vóór deze).
    """
    locaties = PickupLocation.objects.filter(tenant=tenant, is_active=True)
    return {dag for locatie in locaties for dag in locatie.extra_days_between(start, end)}


def _open_weekdays(tenant: Tenant) -> set[int] | None:
    """Union van open ISO-weekdagen over actieve locaties, of None (geen restrictie).

    None betekent "alle dagen open": als een actieve locatie lege open_days heeft
    (alle dagen) of er geen actieve locaties zijn, legt niets een weekdag-beperking op.
    """
    locaties = PickupLocation.objects.filter(tenant=tenant, is_active=True)
    weekdagen: set[int] = set()
    for locatie in locaties:
        if not locatie.open_days:
            return None
        weekdagen.update(locatie.open_days)
    if not weekdagen:
        return None
    return weekdagen
