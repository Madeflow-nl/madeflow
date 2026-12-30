"""Berichten van en naar CCV's Payment API: antwoord, transactie en fout (CCV_2a).

Dit bestand kent geen bakkerij en geen sleutel. Het zegt wat een antwoord van CCV
betekent, en op één plek of een fout definitief of onzeker is (``error_from_response``),
zodat de stekker (CCV_4) dat niet per aanroep opnieuw hoeft te bedenken (ADR-0020 regel 3).

Bron voor de vorm: ``https://api.psp.ccv.eu/api/v1/openapi`` en
``https://developer.myccv.eu``. Wat alleen de simulator kan uitwijzen staat als aanname
in ``docs/features/ccv-pinterminal.md``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

import requests

from core.logging import get_logger

logger = get_logger(__name__)

TERMINAL_BUSY_CODE = "TERMINAL_ALREADY_IN_USE"
# Deze 4xx-codes zeggen niets over de opdracht zelf: de uitkomst blijft onbekend.
_ONZEKERE_4XX = frozenset({408, 409, 425, 429})


@dataclass(frozen=True)
class CcvResponse:
    """Het kale antwoord van het transport; ``body`` is de ontlede JSON of ``None``."""

    status_code: int
    body: Any = None
    headers: Mapping[str, str] = field(default_factory=dict)


class CcvTransportError(Exception):
    """Het transport kreeg geen antwoord (time-out, netwerk). De uitkomst is onbekend."""


class CcvTransport(Protocol):
    def __call__(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: dict[str, Any] | None,
        params: Mapping[str, str] | None,
        timeout: float,
    ) -> CcvResponse:
        """Doe één aanroep. Raises ``CcvTransportError`` zonder antwoord."""


class CcvError(Exception):
    """CCV nam de aanroep niet (aantoonbaar) aan.

    ``definitive``: ``True`` = bewezen afgewezen; ``False`` = uitkomst onbekend, de betaling
    kan bij CCV bestaan. ``busy``: de terminal is nog met een andere betaling bezig.
    ``transaction_reference``: als CCV er een meegaf, de transactie om na te vragen.
    """

    def __init__(
        self,
        message: str,
        *,
        definitive: bool,
        busy: bool = False,
        status_code: int | None = None,
        failure_code: str = "",
        transaction_reference: str = "",
    ) -> None:
        super().__init__(message)
        self.definitive = definitive
        self.busy = busy
        self.status_code = status_code
        self.failure_code = failure_code
        self.transaction_reference = transaction_reference


@dataclass(frozen=True)
class CcvTransaction:
    """Wat de kassa uit een transactie van CCV nodig heeft. ``status`` is CCV's eigen woord."""

    reference: str
    status: str
    failure_code: str = ""
    amount: Decimal | None = None
    customer_receipt: str = ""
    merchant_receipt: str = ""
    journal_receipt: str = ""
    e_journal: str = ""
    print_customer_receipt: bool = False
    ask_customer_identification: bool = False
    ask_customer_signature: bool = False
    ask_merchant_signature: bool = False
    # SoftPOS (Tap to Pay): het kenmerk dat de deeplink naar de CCV SoftPOS-app meekrijgt.
    method_transaction_id: str = ""
    # Alleen voor logging en uitleg, nooit om op te beslissen.
    terminal_error: Mapping[str, str] = field(default_factory=dict)
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)


def requests_transport(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str],
    json_body: dict[str, Any] | None,
    params: Mapping[str, str] | None,
    timeout: float,
) -> CcvResponse:
    """Het echte transport: één aanroep, geen redirects, geen herhaling."""
    try:
        response = requests.request(
            method,
            url,
            headers=dict(headers),
            json=json_body,
            params=dict(params) if params else None,
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        # Alleen de soort fout: de tekst van requests kan de URL met parameters bevatten.
        raise CcvTransportError(type(exc).__name__) from exc
    try:
        body = response.json()
    except ValueError:
        body = None
    return CcvResponse(status_code=response.status_code, body=body, headers=response.headers)


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def transaction_from_body(body: Mapping[str, Any]) -> CcvTransaction:
    details = body.get("details")
    details = details if isinstance(details, Mapping) else {}
    terminal_error = details.get("terminalError")
    amount: Decimal | None
    try:
        amount = Decimal(str(body["amount"])) if "amount" in body else None
    except InvalidOperation:
        amount = None
    return CcvTransaction(
        reference=_text(body.get("reference")),
        status=_text(body.get("status")).lower(),
        failure_code=_text(body.get("failureCode")).lower(),
        amount=amount,
        customer_receipt=_text(details.get("customerReceipt")),
        merchant_receipt=_text(details.get("merchantReceipt")),
        journal_receipt=_text(details.get("journalReceipt")),
        e_journal=_text(details.get("eJournal")) or _text(details.get("ejournal")),
        print_customer_receipt=details.get("printCustomerReceipt") is True,
        ask_customer_identification=details.get("askCustomerIdentification") is True,
        ask_customer_signature=details.get("askCustomerSignature") is True,
        ask_merchant_signature=details.get("askMerchantSignature") is True,
        method_transaction_id=_text(body.get("methodTransactionId"))
        or _text(details.get("methodTransactionId")),
        terminal_error={
            str(key): _text(value)
            for key, value in (
                terminal_error if isinstance(terminal_error, Mapping) else {}
            ).items()
        },
        raw=dict(body),
    )


def error_from_response(response: CcvResponse) -> CcvError:
    """Vertaal een foutantwoord naar definitief of onzeker. De enige plek die dit beslist.

    - 4xx is een bewezen afwijzing (foute invoer, foute sleutel, onbekende referentie),
      behalve de codes die alleen over het verkeer gaan.
    - 500 met de melding dat de terminal bezet is: bewezen afgewezen, en "bezet".
    - Elke andere 5xx: onbekend. De opdracht kan de terminal bereikt hebben.
    """
    body = response.body if isinstance(response.body, Mapping) else {}
    status = response.status_code
    failure_code = _text(body.get("failureCode")).lower()
    busy = status >= 500 and TERMINAL_BUSY_CODE in json.dumps(body, default=str)
    definitive = busy or (400 <= status < 500 and status not in _ONZEKERE_4XX)
    error = CcvError(
        f"CCV antwoordde met HTTP {status}"
        + (f" ({failure_code})" if failure_code else "")
        + (": " + _text(body.get("message")) if body.get("message") else ""),
        definitive=definitive,
        busy=busy,
        status_code=status,
        failure_code=failure_code,
        transaction_reference=_text(body.get("transactionReference")),
    )
    logger.warning(
        "ccv_request_failed",
        status_code=status,
        failure_code=failure_code,
        error_type=_text(body.get("type")),
        helpdesk_reference=_text(body.get("reference")),
        definitive=definitive,
        busy=busy,
    )
    return error
