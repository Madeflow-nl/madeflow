"""Korte tafelnamen voor de smalle balk met open tafels.

De balk rechts in de kassa is ca. 68 px breed: daar past "T1", geen "Terras 1".
De regel staat hier en niet in de JavaScript, zodat hij een test heeft en de
balk en eventuele andere lijsten hetzelfde zeggen.

Regel (keuze 10 okt 2026, PLAN_KASSA_TAFELS_QV):
- "Tafel 2" wordt "2": het woord tafel voegt niets toe.
- "Terras 1" wordt "T1": eerste letter plus nummer.
- Botsen twee korte namen ("Terras 1" en "Tuin 1" zijn allebei "T1"), dan de
  eerste twee letters: "Te1" en "Tu1". Botst dat nog, dan de volle naam.
- Een naam zonder nummer ("Bar") wordt zijn eerste drie tekens.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any

_MAX_ZONDER_NUMMER = 3


def korte_tafelnamen(namen: Iterable[str]) -> dict[str, str]:
    """Geef per tafelnaam een korte naam die binnen deze set uniek is.

    Contract: elke ingevoerde naam komt als sleutel terug; dubbele invoernamen
    krijgen dezelfde korte naam. Een korte naam is nooit leeg.
    """
    uniek = list(dict.fromkeys(namen))
    eerste = {naam: _kort(naam, letters=1) for naam in uniek}
    telling = Counter(eerste.values())
    tweede = {
        naam: (_kort(naam, letters=2) if telling[kort] > 1 else kort)
        for naam, kort in eerste.items()
    }
    telling = Counter(tweede.values())
    return {
        naam: ((naam.strip() or "?") if telling[kort] > 1 else kort)
        for naam, kort in tweede.items()
    }


def _kort(naam: str, *, letters: int) -> str:
    """De korte vorm van een naam, met ``letters`` beginletters voor het nummer."""
    woorden = naam.split()
    if not woorden:
        return naam or "?"
    nummer = woorden[-1] if len(woorden) > 1 and woorden[-1].isdigit() else ""
    if not nummer:
        return naam.strip()[:_MAX_ZONDER_NUMMER]
    if woorden[0].casefold() == "tafel" and letters == 1:
        return nummer
    begin = woorden[0][:letters]
    return begin[:1].upper() + begin[1:].lower() + nummer


def met_korte_namen(staten: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Zet ``kort`` op elke tafelstaat, uniek over alle tafels van de zaal.

    Over ALLE tafels en niet alleen de bezette, zodat een korte naam niet
    verspringt als er een tafel bij komt of vrij gaat.
    """
    kort = korte_tafelnamen(staat["naam"] for staat in staten)
    for staat in staten:
        staat["kort"] = kort[staat["naam"]]
    return staten
