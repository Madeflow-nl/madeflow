"""CSV schrijven zonder dat een cel als formule wordt uitgevoerd.

Een klant kiest zelf zijn naam, bedrijfsnaam en adres. Begint zo'n waarde met ``=``,
``+``, ``-`` of ``@``, dan voert een rekenblad haar bij het openen van de export uit
als formule (CSV-injectie). ``veilige_writer`` zet daarom een apostrof voor zulke
tekstcellen. Bedragen, percentages, telefoonnummers en het losse streepje blijven ongemoeid:
bestaande exports en de import in een boekhoudpakket veranderen daardoor niet.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable
from typing import Any

# Begint met + of - en bevat verder alleen cijfers en leestekens: een bedrag, percentage,
# telefoonnummer of het losse streepje voor "geen waarde". Zonder letters of = kan een
# rekenblad daar hooguit een som van maken, geen functie of koppeling.
_ONSCHULDIG = re.compile(r"^[+-][\d\s()+.,/%-]*$")
_FORMULETEKENS = ("=", "+", "-", "@", "\t", "\r")


def veilige_cel(waarde: Any) -> Any:
    """Geef *waarde* terug, met een apostrof ervoor als een rekenblad haar zou uitvoeren."""
    if not isinstance(waarde, str) or not waarde:
        return waarde
    if waarde.startswith(_FORMULETEKENS) and not _ONSCHULDIG.match(waarde):
        return "'" + waarde
    return waarde


class _VeiligeWriter:
    def __init__(self, writer: Any) -> None:
        self._writer = writer

    def writerow(self, rij: Iterable[Any]) -> Any:
        return self._writer.writerow([veilige_cel(cel) for cel in rij])

    def writerows(self, rijen: Iterable[Iterable[Any]]) -> None:
        for rij in rijen:
            self.writerow(rij)


def veilige_writer(bestand: Any, **opties: Any) -> _VeiligeWriter:
    """Als ``csv.writer``, maar elke cel gaat eerst door :func:`veilige_cel`."""
    return _VeiligeWriter(csv.writer(bestand, **opties))
