"""Geldvelden op een instellingen-tab: waarde met komma tonen, fout bij het veld (NL-14b).

Hoort bij `core.forms.BedragField`. Een tab redirect na elke POST; de getypte tekst van een
geweigerd bedrag en de melding gaan daarom één keer via de sessie mee terug, zodat de fout bij
het veld staat en de tekst niet weg is (zelfde patroon als de verzendmails).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import Any

from django import forms
from django.http import HttpRequest


def bedrag_als_invoer(waarde: Decimal | None) -> str:
    """Het bedrag zoals het in een invoerveld staat: komma, geen duizendpunt, niets afgerond.

    Bewust niet per taal: `BedragField` leest een komma altijd als decimaal, dus wat hier
    uitkomt wordt bij opslaan exact weer hetzelfde bedrag. `None` geeft een leeg veld.
    """
    if waarde is None:
        return ""
    return f"{waarde:f}".replace(".", ",")


def onthoud_bedragfouten(
    request: HttpRequest, sleutel: str, velden: Iterable[str], *formulieren: forms.Form
) -> None:
    """Bewaar per geweigerd bedragveld de getypte tekst en de melding voor de volgende GET."""
    fouten: dict[str, dict[str, str]] = {}
    for form in formulieren:
        for veld in velden:
            if veld in form.fields and veld in form.errors:
                fouten[veld] = {
                    "waarde": str(form[veld].value() or ""),
                    "fout": " ".join(str(fout) for fout in form.errors[veld]),
                }
    if fouten:
        request.session[sleutel] = {**request.session.get(sleutel, {}), **fouten}


def bedragvelden_context(
    request: HttpRequest, sleutel: str, waarden: Mapping[str, Decimal | None]
) -> dict[str, dict[str, Any]]:
    """Per veld `waarde` (met komma) en `fout`; een net geweigerde invoer wint één keer."""
    velden: dict[str, dict[str, Any]] = {
        naam: {"waarde": bedrag_als_invoer(waarde), "fout": ""} for naam, waarde in waarden.items()
    }
    for naam, geweigerd in request.session.pop(sleutel, {}).items():
        if naam in velden:
            velden[naam] = {"waarde": geweigerd["waarde"], "fout": geweigerd["fout"]}
    return velden
