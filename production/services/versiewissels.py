"""Zinnen voor recepten waarvoor een bereiding niet met de geplande versie rekent (ADR-0023).

Gevuld door ``batch_preparation`` in ``ProductionContext.versiewissels``; getoond bovenaan de
productiematrix en op het werkvel, zodat de bakker het ziet waar hij de grammen leest.
"""

from __future__ import annotations

from django.utils.translation import gettext as _


def versiewissel_zinnen(versiewissels: list[dict[str, str]]) -> list[str]:
    """Eén leesbare zin per versiewissel, in de werktaal."""
    zinnen = []
    for wissel in versiewissels:
        if wissel["reden"] == "midden":
            tekst = _(
                "%(recept)s: nieuwe receptversie vanaf %(datum)s. Deze periode rekent nog met de "
                "huidige versie; kies de dagen vóór en vanaf die dag apart."
            )
        elif wissel["reden"] == "botsing":
            tekst = _(
                "%(recept)s: de versie gepland vanaf %(datum)s gaat niet vanzelf in gebruik, het "
                "recept is na het plannen gewijzigd. Er wordt met de huidige versie gerekend."
            )
        else:
            tekst = _(
                "%(recept)s: de versie gepland vanaf %(datum)s is niet door te rekenen. Er wordt "
                "met de huidige versie gerekend."
            )
        zinnen.append(tekst % {"recept": wissel["recept"], "datum": wissel["datum"]})
    return zinnen
