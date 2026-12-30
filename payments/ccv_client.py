"""Client voor CCV's Payment API, alleen voor terminalbetalingen (CCV_2a).

Eén plek die met CCV praat: betaling starten, transactie lezen, intrekken proberen. De
client beslist niets over geld; hij vertaalt alleen. Wat een antwoord betekent, en of een
fout definitief of onzeker is, staat in ``payments/ccv_wire.py``.

Het transport is injecteerbaar: tests en de nagebootste CCV draaien zonder netwerk.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from core.logging import get_logger
from payments.ccv_wire import (
    CcvError,
    CcvResponse,
    CcvTransaction,
    CcvTransport,
    CcvTransportError,
    error_from_response,
    requests_transport,
    transaction_from_body,
)

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

DEFAULT_BASE_URL = "https://api.psp.ccv.eu"
REQUEST_TIMEOUT_SECONDS = 10
# CCV's grens voor de kop Idempotency-Reference; onze sleutel is een UUID van 36 tekens.
MAX_IDEMPOTENCY_REFERENCE = 50
MAX_AMOUNT = Decimal("999999999999")
EVENT_STATUS_CHANGED = "StatusChanged"
EVENT_TERMINAL_MESSAGE = "TerminalMessageUpdate"
# CCV's voorvoegsel van een testsleutel (live is ``l_``); een testsleutel schrijft niets af.
TEST_KEY_PREFIX = "t_"

_CENT = Decimal("0.01")
_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def _amount_as_number(amount: Decimal) -> float:
    """Het bedrag zoals CCV het wil: een getal met hooguit twee decimalen, zonder scheidingstekens.

    Raises:
        CcvError: nul, negatief, te groot of meer dan twee decimalen. Definitief: er is niets
            verstuurd, en afronden zou een ander bedrag afschrijven dan de kassa toont.
    """
    try:
        cents = amount.quantize(_CENT)
    except InvalidOperation as exc:
        raise CcvError("Het bedrag is ongeldig.", definitive=True) from exc
    if cents != amount:
        raise CcvError("Het bedrag heeft meer dan twee decimalen.", definitive=True)
    if cents <= 0:
        raise CcvError("Het bedrag moet groter dan nul zijn.", definitive=True)
    if cents > MAX_AMOUNT:
        raise CcvError("Het bedrag is te groot.", definitive=True)
    return float(cents)


def _checked_reference(reference: str) -> str:
    """Een referentie die veilig in een pad of parameter kan."""
    if not _REFERENCE.fullmatch(reference or ""):
        raise CcvError("Ongeldige transactiereferentie.", definitive=True)
    return reference


class CcvClient:
    """Praat met CCV namens één bakkerij. Herhaalt nooit zelf: dat beslist de aanroeper."""

    def __init__(
        self,
        api_key: str,
        *,
        transport: CcvTransport | None = None,
        base_url: str | None = None,
    ) -> None:
        if not api_key:
            raise ImproperlyConfigured("Geen CCV-sleutel: zonder eigen sleutel geen aanroep.")
        token = base64.b64encode(f"{api_key}:".encode()).decode()
        self._headers = {
            "Authorization": f"Basic {token}",
            "Content-Type": "application/json",
            "User-Agent": "MadeFlow",
        }
        self._transport: CcvTransport = transport or requests_transport
        configured = base_url or getattr(settings, "CCV_API_BASE_URL", "") or DEFAULT_BASE_URL
        self._base_url = configured.rstrip("/")

    def __repr__(self) -> str:
        return f"CcvClient(base_url={self._base_url!r})"

    @property
    def base_url(self) -> str:
        """Het adres van CCV waar deze client mee praat (zonder sleutel)."""
        return self._base_url

    def _call(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: Mapping[str, str] | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> CcvResponse:
        try:
            return self._transport(
                method,
                f"{self._base_url}/api/v1{path}",
                headers={**self._headers, **(extra_headers or {})},
                json_body=json_body,
                params=params,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
        except CcvTransportError as exc:
            logger.warning("ccv_request_unanswered", path=path.split("/")[1], error=str(exc))
            raise CcvError("Geen antwoord van CCV.", definitive=False) from exc

    def start_terminal_payment(
        self,
        *,
        amount: Decimal,
        idempotency_reference: str,
        terminal_id: str,
        management_system_id: str = "",
        ip: str | None = None,
        port: int | None = None,
        merchant_order_reference: str = "",
        description: str = "",
        notification_url: str = "",
        language: str = "nld",
    ) -> CcvTransaction:
        """Start een betaling op de terminal. Dezelfde sleutel is dezelfde betaling.

        Raises:
            CcvError: niet aangenomen; ``definitive`` zegt of dat zeker is.
        """
        number = _amount_as_number(amount)
        if not idempotency_reference or len(idempotency_reference) > MAX_IDEMPOTENCY_REFERENCE:
            raise CcvError("Ongeldige idempotentiesleutel.", definitive=True)
        if not terminal_id:
            raise CcvError("Geen terminal-id.", definitive=True)
        details: dict[str, Any] = {
            "terminalId": terminal_id,
            "accessProtocol": "OPI_NL",
            "operatingEnvironment": "ATTENDED",
            "merchantLanguage": language.upper(),
        }
        if management_system_id:
            details["managementSystemId"] = management_system_id
        if ip and port:
            details["ip"] = ip
            details["port"] = port
        body: dict[str, Any] = {
            "amount": number,
            "currency": "eur",
            "method": "terminal",
            "language": language,
            "details": details,
        }
        if merchant_order_reference:
            body["merchantOrderReference"] = merchant_order_reference
        if description:
            body["description"] = description
        if notification_url:
            body["notificationRequests"] = [
                {"eventType": event, "notificationUrl": notification_url}
                for event in (EVENT_STATUS_CHANGED, EVENT_TERMINAL_MESSAGE)
            ]
        response = self._call(
            "POST",
            "/payment",
            json_body=body,
            extra_headers={"Idempotency-Reference": idempotency_reference},
        )
        if response.status_code != 200:
            raise error_from_response(response)
        transaction = transaction_from_body(response.body) if _is_object(response.body) else None
        if transaction is None or not transaction.reference:
            # Aangenomen maar zonder kenmerk: de betaling kan bestaan en is niet na te vragen.
            raise CcvError("CCV gaf geen transactiereferentie terug.", definitive=False)
        return transaction

    def start_softpos_payment(
        self,
        *,
        amount: Decimal,
        idempotency_reference: str,
        terminal_id: str,
        merchant_order_reference: str = "",
        description: str = "",
        notification_url: str = "",
        language: str = "nld",
    ) -> CcvTransaction:
        """Start een SoftPOS-betaling (Tap to Pay op het toestel zelf, PLAN_KASSA_HANDHELD C17).

        Zelfde regels als ``start_terminal_payment``; CCV wil hier alleen het terminal-ID van de
        SoftPOS-installatie op dit toestel. Het antwoord draagt ``methodTransactionId`` voor de
        deeplink naar de app.

        Raises:
            CcvError: niet aangenomen, of aangenomen zonder ``methodTransactionId`` (onzeker:
                de betaling kan bestaan, maar de app is niet te openen).
        """
        number = _amount_as_number(amount)
        if not idempotency_reference or len(idempotency_reference) > MAX_IDEMPOTENCY_REFERENCE:
            raise CcvError("Ongeldige idempotentiesleutel.", definitive=True)
        if not terminal_id:
            raise CcvError("Geen terminal-id.", definitive=True)
        body: dict[str, Any] = {
            "amount": number,
            "currency": "eur",
            "method": "softpos",
            "language": language,
            "details": {"terminalId": terminal_id},
        }
        if merchant_order_reference:
            body["merchantOrderReference"] = merchant_order_reference
        if description:
            body["description"] = description
        if notification_url:
            body["notificationRequests"] = [
                {"eventType": EVENT_STATUS_CHANGED, "notificationUrl": notification_url}
            ]
        response = self._call(
            "POST",
            "/payment",
            json_body=body,
            extra_headers={"Idempotency-Reference": idempotency_reference},
        )
        if response.status_code != 200:
            raise error_from_response(response)
        transaction = transaction_from_body(response.body) if _is_object(response.body) else None
        if transaction is None or not transaction.reference:
            raise CcvError("CCV gaf geen transactiereferentie terug.", definitive=False)
        if not transaction.method_transaction_id:
            raise CcvError("CCV gaf geen SoftPOS-kenmerk terug.", definitive=False)
        return transaction

    def get_transaction(self, reference: str) -> CcvTransaction:
        """Lees de transactie. Muteert niets.

        Raises:
            CcvError: geen leesbaar antwoord; een onleesbaar antwoord is nooit "mislukt".
        """
        checked = _checked_reference(reference)
        response = self._call("GET", f"/transaction/{checked}")
        if response.status_code != 200:
            raise error_from_response(response)
        if not _is_object(response.body):
            raise CcvError("Onleesbaar antwoord van CCV.", definitive=False, status_code=200)
        return transaction_from_body(response.body)

    def cancel(self, reference: str) -> bool:
        """Vraag CCV de betaling in te trekken. ``True`` = CCV stond het toe.

        ``False`` = geweigerd; dat heeft geen effect op de betaling. Ook ``True`` is nog geen
        bewijs dat de betaling dood is: lees daarna de transactie.

        Raises:
            CcvError: elk ander antwoord dan toegestaan of geweigerd.
        """
        checked = _checked_reference(reference)
        response = self._call("POST", "/cancel", params={"reference": checked})
        if response.status_code == 200:
            return True
        if response.status_code == 400:
            return False
        raise error_from_response(response)

    def verify_key(self) -> bool:
        """Werkt deze sleutel bij CCV? ``True`` = aangenomen, ``False`` = geweigerd (401).

        Een goedkope aanroep die niets aanmaakt (de lijst met betaalmethoden).

        Raises:
            CcvError: elk ander antwoord, of geen antwoord: dan weten we het niet.
        """
        response = self._call("GET", "/method")
        if response.status_code == 200:
            return True
        if response.status_code == 401:
            return False
        raise error_from_response(response)

    def get_notification_keys(self) -> list[dict[str, Any]]:
        """De publieke sleutels (JWK) waarmee CCV zijn notificaties ondertekent.

        Raises:
            CcvError: geen leesbare sleutelset.
        """
        response = self._call("GET", "/notifications/jwk")
        if response.status_code != 200:
            raise error_from_response(response)
        keys = response.body.get("keys") if _is_object(response.body) else None
        if not isinstance(keys, list):
            raise CcvError("Onleesbare sleutelset van CCV.", definitive=False, status_code=200)
        return [dict(key) for key in keys if isinstance(key, Mapping)]


def _is_object(body: Any) -> bool:
    return isinstance(body, Mapping)


def key_is_allowed(api_key: str) -> bool:
    """Mag deze sleutel gebruikt worden? Tot de boekhouding er is alleen een testsleutel.

    Slot (koude blik 22 nov 2026): een CCV-pin komt nog niet in dagomzet en afsluiting
    (CCV_6c/6d). Alles wat niet aantoonbaar een testsleutel is, is geweigerd.
    ``CCV_LIVE_KEYS_ALLOWED`` haalt het slot eraf.
    """
    if getattr(settings, "CCV_LIVE_KEYS_ALLOWED", False):
        return True
    return api_key.startswith(TEST_KEY_PREFIX)


def client_for_tenant(tenant: Tenant, *, transport: CcvTransport | None = None) -> CcvClient:
    """De client met de eigen CCV-sleutel van deze bakkerij (fail-closed).

    Raises:
        ImproperlyConfigured: geen eigen sleutel (nooit een sleutel van het platform), of
            een sleutel die nog niet mag (zie ``key_is_allowed``).
    """
    from payments.models import TenantPaymentSettings

    instellingen = TenantPaymentSettings.objects.filter(tenant=tenant).first()
    api_key = instellingen.ccv_api_key if instellingen is not None else ""
    if not api_key:
        raise ImproperlyConfigured(
            f"Bakkerij {tenant.pk} heeft geen eigen CCV-sleutel; er is geen terugval."
        )
    if not key_is_allowed(api_key):
        raise ImproperlyConfigured(
            f"Bakkerij {tenant.pk} heeft een CCV-sleutel die geen testsleutel is; "
            "echt pinnen via CCV staat nog dicht."
        )
    return CcvClient(api_key, transport=transport)
