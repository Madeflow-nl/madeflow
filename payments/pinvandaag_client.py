"""Client voor Pin Vandaag's REST API v2, alleen voor terminalbetalingen (PV_2b).

Eén plek die met Pin Vandaag praat: betaling starten, status lezen, afbreken, de laatste
transactie op de terminal lezen. De client beslist niets over geld; hij vertaalt alleen.
Wat een antwoord betekent, en of een fout definitief, onzeker of "bezet" is, staat in
``payments/pinvandaag_wire.py``.

Twee harde regels:
- Nooit zelf herhalen en nooit een reserve-host. Pin Vandaag weigert een dubbele
  ``ownReference`` niet; een herhaalde start kan een tweede betaling op de terminal zetten.
- Slot: zolang ``PINVANDAAG_LIVE_ALLOWED`` uit staat geeft ``client_for_tenant`` geen client.
  Pin Vandaag kent geen testsleutels; elke aanroep is echt.

Het transport is injecteerbaar: tests en de nagebootste Pin Vandaag draaien zonder netwerk.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from core.logging import get_logger
from payments.pinvandaag_wire import (
    PinVandaagError,
    PvResponse,
    PvTransaction,
    PvTransport,
    PvTransportError,
    error_from_response,
    is_busy_message,
    requests_transport,
    transaction_from_body,
    uncertain_body_error,
    unwrap,
)

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

BASE_URL = "https://rest-api.pinvandaag.com/V2"
REQUEST_TIMEOUT_SECONDS = 10
MAX_AMOUNT_CENTS = 99_999_999
LIVE_SETTING = "PINVANDAAG_LIVE_ALLOWED"

_CENT = Decimal("0.01")
# Terminal-ID en transactie-ID gaan in de body, niet in een pad; toch alleen veilige tekens.
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_OWN_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def amount_in_cents(amount: Decimal) -> int:
    """Het bedrag zoals Pin Vandaag het wil: een geheel aantal centen.

    Raises:
        PinVandaagError: nul, negatief, te groot of meer dan twee decimalen. Definitief: er is
            niets verstuurd, en afronden zou een ander bedrag afschrijven dan de kassa toont.
    """
    try:
        cents = amount.quantize(_CENT)
    except InvalidOperation as exc:
        raise PinVandaagError("Het bedrag is ongeldig.", definitive=True) from exc
    if cents != amount:
        raise PinVandaagError("Het bedrag heeft meer dan twee decimalen.", definitive=True)
    if cents <= 0:
        raise PinVandaagError("Het bedrag moet groter dan nul zijn.", definitive=True)
    value = int(cents * 100)
    if value > MAX_AMOUNT_CENTS:
        raise PinVandaagError("Het bedrag is te groot.", definitive=True)
    return value


def _checked(pattern: re.Pattern[str], value: str, wat: str) -> str:
    if not pattern.fullmatch(value or ""):
        raise PinVandaagError(f"Ongeldig {wat}.", definitive=True)
    return value


class PinVandaagClient:
    """Praat met Pin Vandaag namens één bakkerij. Herhaalt nooit zelf."""

    def __init__(self, api_key: str, *, transport: PvTransport | None = None) -> None:
        if not api_key:
            raise ImproperlyConfigured(
                "Geen Pin Vandaag-sleutel: zonder eigen sleutel geen aanroep."
            )
        self._headers = {
            "X-API-KEY": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "MadeFlow",
        }
        self._transport: PvTransport = transport or requests_transport

    def __repr__(self) -> str:
        return f"PinVandaagClient(base_url={BASE_URL!r})"

    def _post(self, path: str, body: dict[str, Any]) -> PvResponse:
        try:
            return self._transport(
                "POST",
                f"{BASE_URL}{path}",
                headers=self._headers,
                json_body=body,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
        except PvTransportError as exc:
            logger.warning("pinvandaag_transport_failed", path=path, error_type=str(exc))
            raise PinVandaagError(
                "Geen antwoord van Pin Vandaag; de uitkomst is onbekend.", definitive=False
            ) from exc

    def _transaction(self, response: PvResponse) -> PvTransaction:
        if not 200 <= response.status_code < 300:
            raise error_from_response(response)
        body = unwrap(response.body)
        if body is None:
            raise uncertain_body_error(response)
        return transaction_from_body(body)

    def start(
        self,
        *,
        terminal_id: str,
        amount: Decimal,
        own_reference: str,
        callback_url: str,
    ) -> PvTransaction:
        """Start een betaling op de terminal.

        Raises:
            PinVandaagError: ``definitive`` bij een bewezen afwijzing (ook "bezet");
                anders is de uitkomst onbekend en kan de betaling op de terminal staan.
        """
        body: dict[str, Any] = {
            "terminal_id": _checked(_ID, terminal_id, "terminal-ID"),
            "amount": amount_in_cents(amount),
            "ownReference": _checked(_OWN_REFERENCE, own_reference, "eigen referentie"),
        }
        # Zonder bereikbaar https-adres geen callback; de statuscheck en de opruimtaak lezen
        # de uitkomst dan zelf.
        if callback_url:
            body["callbackUrl"] = callback_url
        response = self._post("/instore/transactions/start", body)
        transaction = self._transaction(response)
        if transaction.transaction_id:
            return transaction
        # 2xx zonder transactie: een weigering in tekst ("bezet", status failed) is bewezen;
        # al het andere is onbekend.
        if transaction.status == "failed" or is_busy_message(transaction.error_msg):
            raise PinVandaagError(
                "Pin Vandaag weigerde de betaling"
                + (f": {transaction.error_msg}" if transaction.error_msg else ""),
                definitive=True,
                busy=is_busy_message(transaction.error_msg),
                status_code=response.status_code,
            )
        raise uncertain_body_error(response)

    def status(self, *, terminal_id: str, transaction_id: str) -> PvTransaction:
        """Lees de stand van één transactie. Muteert niets."""
        response = self._post(
            "/instore/transactions/status",
            {
                "terminal_id": _checked(_ID, terminal_id, "terminal-ID"),
                "transaction_id": _checked(_ID, transaction_id, "transactie-ID"),
            },
        )
        return self._transaction(response)

    def stop(self, *, terminal_id: str, transaction_id: str) -> PvTransaction:
        """Vraag de terminal de betaling af te breken. Bewijst niets: lees daarna de status."""
        response = self._post(
            "/instore/transactions/stop",
            {
                "terminal_id": _checked(_ID, terminal_id, "terminal-ID"),
                "transaction_id": _checked(_ID, transaction_id, "transactie-ID"),
            },
        )
        return self._transaction(response)

    def last_transaction(self, *, terminal_id: str) -> PvTransaction | None:
        """De laatste transactie op de terminal, of ``None`` als er nog geen is.

        Raises:
            PinVandaagError: geen of geen leesbaar antwoord; dan weten we het niet.
        """
        response = self._post(
            "/instore/transactions/last_transaction",
            {"terminal_id": _checked(_ID, terminal_id, "terminal-ID")},
        )
        if not 200 <= response.status_code < 300:
            raise error_from_response(response)
        body = unwrap(response.body)
        if body is None:
            if response.body in ({}, [], {"data": None}, {"data": []}):
                return None
            raise uncertain_body_error(response)
        transaction = transaction_from_body(body)
        if not transaction.transaction_id and not transaction.own_reference:
            return None
        return transaction


def live_allowed() -> bool:
    """Staat echt pinnen via Pin Vandaag open? Standaard niet (slot, PV_8)."""
    return bool(getattr(settings, LIVE_SETTING, False))


def client_for_tenant(tenant: Tenant, *, transport: PvTransport | None = None) -> PinVandaagClient:
    """De client met de eigen Pin Vandaag-sleutel van deze bakkerij (fail-closed).

    Raises:
        ImproperlyConfigured: geen eigen sleutel (nooit een sleutel van het platform), of het
            slot ``PINVANDAAG_LIVE_ALLOWED`` staat dicht.
    """
    from payments.models import TenantPaymentSettings

    instellingen = TenantPaymentSettings.objects.filter(tenant=tenant).first()
    api_key = instellingen.pinvandaag_api_key if instellingen is not None else ""
    if not api_key:
        raise ImproperlyConfigured(
            f"Bakkerij {tenant.pk} heeft geen eigen Pin Vandaag-sleutel; er is geen terugval."
        )
    if not live_allowed():
        raise ImproperlyConfigured(
            f"Echt pinnen via Pin Vandaag staat nog dicht ({LIVE_SETTING}); "
            f"bakkerij {tenant.pk} krijgt geen client."
        )
    return PinVandaagClient(api_key, transport=transport)
