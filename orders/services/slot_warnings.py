"""Config-gap waarschuwingen voor de tijdsblokken-tab (read-side, COMMIT_5).

``config_warnings`` is een pure functie: het krijgt de AL-geladen slots mee en doet
geen DB-query (geen N+1). De waarschuwingen zijn informatief (een UX-nudge), nooit
blokkerend: fail-closed geldt voor data-integriteit, niet voor deze hints. De functie
raised dan ook niet bij rommelige input, ze geeft hooguit minder waarschuwingen terug.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext as _
from django.utils.translation import pgettext

from orders.models import PickupSlot

if TYPE_CHECKING:
    from orders.models import PickupLocation


# Dagnaam middenin een zin: Nederlands en Frans in kleine letters, Engels en Duits met hoofdletter.
def _weekday_in_zin(weekday: int) -> str:
    """Geef de dagnaam voor midden in een zin, vertaald naar de actieve taal."""
    namen = {
        1: pgettext("weekdag in zin", "maandag"),
        2: pgettext("weekdag in zin", "dinsdag"),
        3: pgettext("weekdag in zin", "woensdag"),
        4: pgettext("weekdag in zin", "donderdag"),
        5: pgettext("weekdag in zin", "vrijdag"),
        6: pgettext("weekdag in zin", "zaterdag"),
        7: pgettext("weekdag in zin", "zondag"),
    }
    return namen.get(weekday, str(weekday))


def _parse_time(value: Any) -> time | None:
    """Parse een ``HH:MM``-string naar ``time``; geef ``None`` bij ongeldige invoer."""
    try:
        return datetime.strptime(value, "%H:%M").time()
    except (ValueError, TypeError):
        return None


def config_warnings(
    location: PickupLocation,
    opening_schedule: dict[str, Any] | None,
    slots: list[PickupSlot],
) -> list[str]:
    """Geef informatieve waarschuwingen over gaten tussen openingstijden en blokken.

    Twee soorten: een dag die open is maar geen blokken heeft, en een blok dat (deels)
    buiten de openingstijden van die dag valt. Pure functie: ``slots`` is de al-geladen
    lijst voor deze locatie, er wordt niet gequeried.
    """
    schedule = opening_schedule or {}
    slots_by_day: dict[int, list[PickupSlot]] = defaultdict(list)
    for slot in slots:
        slots_by_day[slot.weekday].append(slot)

    warnings: list[str] = []
    for weekday in range(1, 8):
        day = schedule.get(str(weekday), {})
        if not day.get("open"):
            continue
        label = _weekday_in_zin(weekday)
        day_slots = slots_by_day.get(weekday, [])
        if not day_slots:
            warnings.append(_("Open op %(dag)s maar nog geen blokken ingesteld.") % {"dag": label})
            continue
        open_from = _parse_time(day.get("from"))
        open_until = _parse_time(day.get("until"))
        if open_from is None or open_until is None:
            continue
        for slot in day_slots:
            if slot.start_time < open_from or slot.end_time > open_until:
                warnings.append(
                    _(
                        "Blok %(van)s-%(tot)s op %(dag)s valt buiten de openingstijden "
                        "(%(open)s-%(sluit)s)."
                    )
                    % {
                        "van": f"{slot.start_time:%H:%M}",
                        "tot": f"{slot.end_time:%H:%M}",
                        "dag": label,
                        "open": day["from"],
                        "sluit": day["until"],
                    }
                )
    return warnings
