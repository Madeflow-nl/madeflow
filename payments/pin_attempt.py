"""Het model van een pinpoging, los van welke betaalaanbieder dan ook (ADR-0020).

Pure code: geen aanbieder-kennis, geen database, geen netwerk. Alles wat over een
pinbetaling beslist leunt op dit model; een aanbieder vertaalt er alleen naartoe.

De zeven regels over het geld (ADR-0020, regel 3):

1. Betaald is een eindpunt en wordt nooit overschreven.
2. Een poging sterft alleen op positief bewijs van de aanbieder. Onbekend, onleesbaar
   of time-out is levend.
3. Een onzekere verzending wordt nooit als afgewezen geboekt.
4. Dezelfde sleutel is dezelfde poging; hooguit één levende poging per bestelling en
   per terminal.
5. Lokaal wordt nooit ingetrokken wat bij de aanbieder nog leeft; lukt intrekken niet,
   dan opzij.
6. Opzij is geen einde: komt het geld alsnog, dan landt het.
7. Wat er met de bestelling gebeurt bij betaald of dood is voor elke aanbieder gelijk.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from typing import Protocol


class PinAttemptState(StrEnum):
    """De levensloop van één pinpoging. Afgeleid, niet opgeslagen."""

    RESERVED = "reserved"  # lokaal vastgelegd, aanbieder nog niet gesproken
    UNCERTAIN_SENT = "uncertain_sent"  # verstuurd, antwoord kwam niet terug
    ON_TERMINAL = "on_terminal"  # aanbieder heeft de opdracht, wacht op de kaart
    NEEDS_HUMAN = "needs_human"  # aanbieder weet de uitkomst zelf niet
    PAID = "paid"  # geld is binnen; eindpunt
    FAILED = "failed"  # geweigerd, of definitief afgewezen bij het versturen
    CANCELLED = "cancelled"  # bewezen ingetrokken bij de aanbieder
    EXPIRED = "expired"  # aanbieder liet hem verlopen


LIVE_STATES = frozenset(
    {
        PinAttemptState.RESERVED,
        PinAttemptState.UNCERTAIN_SENT,
        PinAttemptState.ON_TERMINAL,
        PinAttemptState.NEEDS_HUMAN,
    }
)
DEAD_STATES = frozenset(
    {PinAttemptState.FAILED, PinAttemptState.CANCELLED, PinAttemptState.EXPIRED}
)

_CREATION_RESERVED = "reserved"
_CREATION_AMBIGUOUS = "ambiguous"

_FINAL_BY_STATUS = {
    "paid": PinAttemptState.PAID,
    # Een terugbetaalde betaling is betaald geweest: het eindpunt blijft staan.
    "refunded": PinAttemptState.PAID,
    "failed": PinAttemptState.FAILED,
    "cancelled": PinAttemptState.CANCELLED,
    "expired": PinAttemptState.EXPIRED,
}


class _HasAttemptFields(Protocol):
    status: str
    provider_creation_status: str


def pin_attempt_state(payment: _HasAttemptFields) -> PinAttemptState:
    """Leid de toestand af uit ``status``, ``provider_creation_status`` en ``pos_needs_human_at``.

    Waarheids-contract (regel 2): alleen een bekende eindstatus telt als einde. Een
    onbekende of lege status wordt nooit als dood of betaald gelezen maar als een
    verzending waarvan de uitkomst onzeker is. Een levende poging zonder
    intentieprotocol (legacy) of met een geaccepteerde verzending staat op de terminal.
    """
    final = _FINAL_BY_STATUS.get(payment.status)
    if final is not None:
        return final
    if payment.status != "pending":
        return PinAttemptState.UNCERTAIN_SENT
    # De aanbieder weet de uitkomst zelf niet. Alleen op een levende poging: een eindstatus
    # hierboven wint altijd van dit tijdstempel.
    if getattr(payment, "pos_needs_human_at", None) is not None:
        return PinAttemptState.NEEDS_HUMAN
    creation = payment.provider_creation_status
    if creation == _CREATION_RESERVED:
        return PinAttemptState.RESERVED
    if creation == _CREATION_AMBIGUOUS:
        return PinAttemptState.UNCERTAIN_SENT
    return PinAttemptState.ON_TERMINAL


class Verdict(StrEnum):
    """Het enige wat een aanbieder over een betaling mag zeggen."""

    OPEN = "open"  # leeft nog; ook: status die de stekker niet kent
    AUTHORIZED = "authorized"  # geld toegezegd
    PAID = "paid"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    NEEDS_HUMAN = "needs_human"  # aanbieder weet het niet; iemand kijkt op de terminal


MONEY_COMMITTED = frozenset({Verdict.AUTHORIZED, Verdict.PAID})
DEAD = frozenset({Verdict.FAILED, Verdict.CANCELLED, Verdict.EXPIRED})

# De lokale eindstatus die bij een dode uitspraak hoort.
DEAD_STATUS_BY_VERDICT = {
    Verdict.FAILED: "failed",
    Verdict.CANCELLED: "cancelled",
    Verdict.EXPIRED: "expired",
}


class StopOutcome(StrEnum):
    """Wat er uit een stopverzoek komt; de kassa beslist wat ze ermee doet."""

    ALREADY_PAID = "already_paid"  # geld binnen of toegezegd: nooit annuleren
    ALREADY_DONE = "already_done"  # aanbieder sloot zelf af: lokaal meebewegen
    CANCELLED = "cancelled"  # aanbieder trok de opdracht bewezen in
    REFUSED = "refused"  # niet in te trekken: de kassa zet de poging opzij


def decide_stop(verdict: Verdict, cancel: Callable[[], bool]) -> StopOutcome:
    """Beslis wat een stopverzoek oplevert, gegeven de uitspraak van de aanbieder.

    Waarheids-contract (regels 1, 2 en 5):
    - Geld binnen of toegezegd: ``ALREADY_PAID``; ``cancel`` wordt niet aangeroepen.
    - Aanbieder sloot zelf af: ``ALREADY_DONE``; ``cancel`` wordt niet aangeroepen.
    - Aanbieder weet de uitkomst niet (``NEEDS_HUMAN``): ``REFUSED`` zonder intrekken.
      Het geld kan binnen zijn, dus de poging blijft leven en gaat opzij.
    - Anders één poging tot intrekken: ``cancel()`` is alleen waar bij bewezen
      intrekking (``CANCELLED``); elke andere uitkomst is ``REFUSED``.

    Een fout uit ``cancel`` bubbelt door: de aanroeper mag dan niets lokaal intrekken.
    """
    if verdict in MONEY_COMMITTED:
        return StopOutcome.ALREADY_PAID
    if verdict in DEAD:
        return StopOutcome.ALREADY_DONE
    if verdict is Verdict.NEEDS_HUMAN:
        return StopOutcome.REFUSED
    return StopOutcome.CANCELLED if cancel() else StopOutcome.REFUSED
