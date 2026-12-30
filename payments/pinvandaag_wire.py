"""Berichten van Pin Vandaag's REST API v2: antwoord, transactie en fout (PV_2a).

Dit bestand kent geen bakkerij en geen sleutel. Het zegt wat een antwoord van Pin Vandaag
betekent, en op één plek of een fout definitief, onzeker of "bezet" is
(``error_from_response``), zodat de stekker dat niet per aanroep opnieuw bedenkt
(ADR-0020 regel 3).

Bron voor de vorm: de openbare documentatie op pinvandaag.nl/rest-api (gelezen 24 en 26 nov
2026). Die is op punten tegenstrijdig (``transactionId`` naast ``transaction_id``, terminal-ID
als getal of tekst); de parsers lezen daarom beide vormen. Wat alleen een echte terminal kan
uitwijzen staat als aanname in ``docs/features/pinvandaag-pinterminal.md``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import requests
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.logging import get_logger

logger = get_logger(__name__)

STATUS_STARTED = "started"
STATUS_PENDING = "pending"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
LIVE_STATUSES = frozenset({STATUS_STARTED, STATUS_PENDING})
# Een transactie op een CCV-terminal mag hooguit zo vaak worden afgebroken (docs Pin Vandaag).
MAX_CANCELS_CCV = 3

# Deze 4xx-codes zeggen niets over de opdracht zelf: de uitkomst blijft onbekend.
_ONZEKERE_4XX = frozenset({408, 425, 429})
# Hoe Pin Vandaag "terminal is bezig" meldt is niet gedocumenteerd. Tot de proef aan een
# echte terminal het vastlegt (PV_9) herkennen we 409 en deze woorden in de foutmelding.
_BEZET_WOORDEN = ("busy", "in use", "in progress", "bezig", "bezet", "occupied")


@dataclass(frozen=True)
class PvResponse:
    """Het kale antwoord van het transport; ``body`` is de ontlede JSON of ``None``."""

    status_code: int
    body: Any = None


class PvTransportError(Exception):
    """Het transport kreeg geen antwoord (time-out, netwerk). De uitkomst is onbekend."""


class PvTransport(Protocol):
    def __call__(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: dict[str, Any] | None,
        timeout: float,
    ) -> PvResponse:
        """Doe één aanroep. Raises ``PvTransportError`` zonder antwoord."""


class PinVandaagError(Exception):
    """Pin Vandaag nam de aanroep niet (aantoonbaar) aan.

    ``definitive``: ``True`` = bewezen afgewezen; ``False`` = uitkomst onbekend, de betaling
    kan bij Pin Vandaag bestaan. ``busy``: de terminal is nog met een andere betaling bezig.
    ``transaction_id``: als Pin Vandaag er een meegaf, de transactie om na te vragen.
    """

    def __init__(
        self,
        message: str,
        *,
        definitive: bool,
        busy: bool = False,
        status_code: int | None = None,
        transaction_id: str = "",
    ) -> None:
        super().__init__(message)
        self.definitive = definitive
        self.busy = busy
        self.status_code = status_code
        self.transaction_id = transaction_id


@dataclass(frozen=True)
class PvTransaction:
    """Wat de kassa uit een transactie van Pin Vandaag nodig heeft.

    ``status`` is Pin Vandaag's eigen woord, in kleine letters. ``own_reference`` is onze
    eigen referentie (de idempotentiesleutel van de pinpoging), ``created_at`` het moment
    van aanmaken volgens Pin Vandaag (``None`` als het ontbreekt of onleesbaar is).
    """

    transaction_id: str
    status: str
    own_reference: str = ""
    created_at: datetime | None = None
    amount_cents: int | None = None
    receipt: str = ""
    journal_receipt: str = ""
    error_msg: str = ""
    cancel_counter: int | None = None
    # Alleen voor logging en uitleg, nooit om op te beslissen.
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @property
    def is_live(self) -> bool:
        return self.status in LIVE_STATUSES


def requests_transport(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str],
    json_body: dict[str, Any] | None,
    timeout: float,
) -> PvResponse:
    """Het echte transport: één aanroep, geen redirects, geen herhaling, geen reserve-host."""
    try:
        response = requests.request(
            method,
            url,
            headers=dict(headers),
            json=json_body,
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        # Alleen de soort fout: de tekst van requests kan de URL bevatten.
        raise PvTransportError(type(exc).__name__) from exc
    try:
        body = response.json()
    except ValueError:
        body = None
    return PvResponse(status_code=response.status_code, body=body)


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return ""


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _first(body: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in body and body[key] is not None:
            return body[key]
    return None


def _datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = parse_datetime(value.strip().replace(" ", "T", 1))
    except ValueError:
        return None
    if parsed is None:
        return None
    if timezone.is_naive(parsed):
        # Pin Vandaag noemt geen tijdzone; een Nederlandse dienst geeft lokale tijd.
        parsed = timezone.make_aware(parsed)
    return parsed


def unwrap(body: Any) -> Mapping[str, Any] | None:
    """De transactie uit een antwoord: het object zelf, of het eerste onder ``data``."""
    if isinstance(body, Mapping):
        data = body.get("data")
        if isinstance(data, Mapping) and not _first(body, "status", "transactionId"):
            return data
        if isinstance(data, list) and data and isinstance(data[0], Mapping):
            return data[0]
        return body
    if isinstance(body, list) and body and isinstance(body[0], Mapping):
        return body[0]
    return None


def transaction_from_body(body: Mapping[str, Any]) -> PvTransaction:
    """Lees een transactie. Een ontbrekende status blijft leeg: dat is niet definitief."""
    return PvTransaction(
        transaction_id=_text(_first(body, "transactionId", "transaction_id", "id")),
        status=_text(_first(body, "status")).strip().lower(),
        own_reference=_text(_first(body, "ownReference", "own_reference")),
        created_at=_datetime(_first(body, "created_at", "createdAt", "created")),
        amount_cents=_int(_first(body, "amount")),
        receipt=_text(_first(body, "receipt", "customerReceipt", "customer_receipt")),
        journal_receipt=_text(_first(body, "journalReceipt", "journal_receipt")),
        error_msg=_text(_first(body, "errorMsg", "error_msg", "message")),
        cancel_counter=_int(_first(body, "cancel_counter_ccv", "cancelCounterCcv")),
        raw={
            k: v
            for k, v in body.items()
            if str(k).lower() not in {"x-api-key", "apikey", "api_key"}
        },
    )


def is_busy_message(text: str) -> bool:
    lowered = text.lower()
    return any(woord in lowered for woord in _BEZET_WOORDEN)


def error_from_response(response: PvResponse) -> PinVandaagError:
    """Vertaal een foutantwoord naar definitief, onzeker of bezet. De enige plek die dit beslist.

    - 409, of een melding dat de terminal bezig is: bewezen afgewezen, en "bezet".
    - Elke andere 4xx is een bewezen afwijzing (foute invoer, foute sleutel, onbekende
      transactie), behalve de codes die alleen over het verkeer gaan.
    - Elke 5xx: onbekend. De opdracht kan de terminal bereikt hebben.
    """
    body = unwrap(response.body) or {}
    status = response.status_code
    melding = _text(_first(body, "errorMsg", "error_msg", "message", "error"))
    busy = status == 409 or (status < 500 and is_busy_message(melding))
    definitive = busy or (400 <= status < 500 and status not in _ONZEKERE_4XX)
    error = PinVandaagError(
        f"Pin Vandaag antwoordde met HTTP {status}" + (f": {melding}" if melding else ""),
        definitive=definitive,
        busy=busy,
        status_code=status,
        transaction_id=_text(_first(body, "transactionId", "transaction_id")),
    )
    logger.warning(
        "pinvandaag_request_failed",
        status_code=status,
        definitive=definitive,
        busy=busy,
    )
    return error


def uncertain_body_error(response: PvResponse) -> PinVandaagError:
    """Een 2xx zonder leesbare transactie: de uitkomst is onbekend, nooit "mislukt"."""
    return PinVandaagError(
        f"Pin Vandaag gaf HTTP {response.status_code} zonder leesbare transactie",
        definitive=False,
        status_code=response.status_code,
    )
