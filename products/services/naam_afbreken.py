"""Afbreekpunten in productnamen voor de winkelkaart (docs/features/winkelweergave.md).

Een smalle kaart op de computer krijgt een woord als "Desemstarter" niet in één regel. De
browser kent zulke samenstellingen niet en brak dan midden in het woord af zonder streepje
("Desemstarte / r"). Hier zetten we onzichtbare afbreekpunten (U+00AD) uit het Nederlandse
woordenboek van pyphen; de kaart breekt alleen daar, met een streepje.
"""

from __future__ import annotations

import re
from functools import lru_cache

import pyphen

ZACHT_AFBREEKSTREEPJE = "­"
MIN_WOORD = 10  # korter blijft heel: "busbrood", "Poedersuiker" wel
MIN_DEEL = 4  # minstens 4 letters aan elke kant van een afbreekpunt

_WOORD = re.compile(r"[^\W\d_]+")

# Veelvoorkomende achterste delen van samenstellingen in de winkel. Eindigt een woord hierop,
# dan vervallen de afbreekpunten binnen dat deel: de browser kiest het laatste punt dat nog
# past, en zo wordt het "Bloemen-honing" in plaats van "Bloemenho-ning".
STAARTEN = (
    "bonen",
    "borstel",
    "container",
    "honing",
    "koffie",
    "kruiden",
    "likker",
    "meel",
    "meter",
    "noten",
    "pakket",
    "pitten",
    "poeder",
    "rijst",
    "schaafsel",
    "schaal",
    "schraper",
    "staal",
    "starter",
    "stukjes",
    "suiker",
    "verwarmer",
    "vlokken",
    "wekker",
)


@lru_cache(maxsize=1)
def _woordenboek() -> pyphen.Pyphen:
    return pyphen.Pyphen(lang="nl_NL", left=MIN_DEEL, right=MIN_DEEL)


def _naad(woord: str) -> int | None:
    """Plek van de naad vóór de langste bekende staart, als er vóór en na genoeg letters staan."""
    klein = woord.lower()
    for staart in sorted(STAARTEN, key=len, reverse=True):
        naad = len(woord) - len(staart)
        if klein.endswith(staart) and naad >= MIN_DEEL and len(staart) >= MIN_DEEL:
            return naad
    return None


@lru_cache(maxsize=4096)
def naam_met_afbreekpunten(naam: str) -> str:
    """Geef ``naam`` terug met zachte afbreekpunten in woorden van ``MIN_WOORD``+ letters.

    Puur en zonder queries; alleen voor weergave. Zoeken, mandje en bestellingen gebruiken
    de gewone naam. Cijfers, leestekens en korte woorden blijven ongemoeid.
    """

    def _woord(match: re.Match[str]) -> str:
        woord = match.group(0)
        if len(woord) < MIN_WOORD:
            return woord
        punten = _woordenboek().positions(woord)
        naad = _naad(woord)
        if naad is not None:
            punten = [p for p in punten if p <= naad]
            if naad not in punten:
                punten.append(naad)
        delen = [woord[a:b] for a, b in zip([0, *punten], [*punten, len(woord)], strict=True)]
        return ZACHT_AFBREEKSTREEPJE.join(delen)

    return _WOORD.sub(_woord, naam)
