"""Contract voor een vervoerder-adapter (docs/features/verzendkoppeling.md).

Waarheids-contract:
- ``maak_zending`` is idempotent per ``referentie``: bestaat er al een zending met
  die referentie, dan adopteert de adapter hem (een timeout na een geslaagde POST
  mag nooit een tweede label opleveren).
- ``haal_label`` geeft het label op A6, één pagina per pakket (``colli``, multi collo);
  samenvoegen tot A4 doet MadeFlow zelf.
- ``status_rang`` is de enige plek die bepaalt dat een status nooit teruggaat.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

AANGEVRAAGD = "aangevraagd"
LABEL_GEMAAKT = "label_gemaakt"
ONDERWEG = "onderweg"
BEZORGD = "bezorgd"
FOUT = "fout"  # label maken mislukt; buiten de rangorde, een nieuwe poging mag

STATUS_KEUZES = [
    (AANGEVRAAGD, "Aangevraagd"),
    (LABEL_GEMAAKT, "Label gemaakt"),
    (ONDERWEG, "Onderweg"),
    (BEZORGD, "Bezorgd"),
    (FOUT, "Mislukt"),
]
_RANG = {AANGEVRAAGD: 0, LABEL_GEMAAKT: 1, ONDERWEG: 2, BEZORGD: 3}


def status_rang(status: str) -> int:
    """Rang van een status; ``fout`` telt als -1 zodat elke echte status hem vervangt."""
    if status == FOUT:
        return -1
    if status not in _RANG:
        raise ValueError(f"Onbekende zendingstatus: {status!r}")
    return _RANG[status]


class VervoerderFout(Exception):
    """Blijvende fout met een nette Nederlandse reden voor de bakker."""


class VervoerderTijdelijkeFout(VervoerderFout):
    """Timeout, 5xx of 429 na een retry: opnieuw proberen mag."""


@dataclass(frozen=True)
class ZendingAanvraag:
    referentie: str
    soort: str
    naam: str
    straat: str
    huisnummer: str
    toevoeging: str
    postcode: str
    plaats: str
    land: str = "NL"
    omschrijving: str = ""
    # Aantal pakketten naar hetzelfde adres (multi collo); 1 = één label zoals altijd.
    colli: int = 1


@dataclass(frozen=True)
class ZendingResultaat:
    extern_id: str
    barcode: str
    track_url: str


@dataclass(frozen=True)
class RetourAanvraag:
    parent_extern_id: str
    naam: str
    email: str
    # Eigen referentie van de retour: maak_retour adopteert een bestaande retourzending met
    # deze referentie, zodat een time-out na een geslaagde aanvraag geen tweede label maakt.
    referentie: str = ""


@dataclass(frozen=True)
class Statusvertaling:
    status: str
    barcode: str
    track_url: str


@runtime_checkable
class Vervoerder(Protocol):
    def maak_zending(self, aanvraag: ZendingAanvraag) -> ZendingResultaat: ...

    def haal_label(self, extern_id: str, colli: int = 1) -> bytes: ...

    def maak_retour(self, aanvraag: RetourAanvraag) -> ZendingResultaat: ...

    def vertaal_status(
        self, gebeurtenis: Mapping[str, Any], postcode: str
    ) -> Statusvertaling | None: ...

    def controleer_verbinding(self) -> None: ...
