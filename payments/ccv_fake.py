"""Een nagebootste CCV voor tests: de simulatortabel van CCV, zonder netwerk (CCV_2b).

DIT IS EEN AANNAME. Gebouwd uit de openbare specificatie en documentatie
(``https://api.psp.ccv.eu/api/v1/openapi``, ``https://developer.myccv.eu``), niet uit een
proef tegen CCV zelf. De simulatorproef (CCV_11) legt deze nabootsing naast de echte
simulator en stelt hem bij; tot dan is alles wat erop gebouwd is voorlopig.

Gedocumenteerd: de bedragen en hun eindstatus, de velden van een transactie, de regels
van de idempotentiesleutel. Door ons ingevuld (zie ``docs/features/ccv-pinterminal.md``):
dat starten altijd ``pending`` teruggeeft en de uitkomst bij lezen zichtbaar wordt, wat
intrekken per bedrag antwoordt, welke bonnen een mislukte betaling draagt, de tekst van
de bonnen (zelfgemaakt, geen echte bon), welke terminalmeldingen er komen, en de vorm van
de handtekening onder een notificatie (base64 van de kale R en S, 64 bytes).

Alleen voor tests: productiecode importeert dit bestand nooit
(``payments/tests_ccv_fake.py`` bewaakt dat).
"""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from django.utils import timezone

from payments.ccv_wire import CcvResponse

DELAY = timedelta(seconds=10)
IDEMPOTENCY_WINDOW = timedelta(hours=24)

EVENT_STATUS_CHANGED = "StatusChanged"
EVENT_TERMINAL_MESSAGE = "TerminalMessageUpdate"
KEY_ID = "nep-sleutel-1"

CANCEL_REFUSED = "refused"  # CCV weigert: geen effect
CANCEL_IGNORED = "ignored"  # CCV staat het toe, de terminal reageert niet
CANCEL_EFFECTIVE = "effective"  # CCV staat het toe en de betaling mislukt erdoor

# De velden waarop CCV twee aanroepen met dezelfde sleutel vergelijkt.
_FINGERPRINT_FIELDS = (
    "transactionType",
    "method",
    "brand",
    "amount",
    "currency",
    "issuer",
    "storeInVault",
)


@dataclass(frozen=True)
class Behaviour:
    """Wat de simulator met één bedrag doet."""

    status: str = "success"
    failure_code: str = ""
    # De eindstatus is er pas na zoveel tijd.
    after: timedelta = timedelta(0)
    # Zo vaak geeft lezen nog ``pending`` voordat de eindstatus zichtbaar is.
    pending_reads: int = 0
    # Starten zelf faalt met deze HTTP-status en code; de transactie bestaat dan als mislukt.
    start_error: tuple[int, str] | None = None
    cancel: str = CANCEL_REFUSED
    # Stuurt CCV een melding bij de eindstatus? (CCV_2b deel 2)
    notifies: bool = True
    terminal_error: bool = False


# Bedrag in hele euro's -> gedrag. Elk ander bedrag: direct gelukt.
SIMULATOR: dict[int, Behaviour] = {
    4: Behaviour("failed", "rejected", start_error=(500, "TERMINAL_ALREADY_IN_USE")),
    5: Behaviour("failed", "processing_error"),
    8: Behaviour("manualintervention"),
    9: Behaviour(after=DELAY),
    10: Behaviour("failed", "processing_error", after=DELAY),
    11: Behaviour("manualintervention", after=DELAY),
    12: Behaviour(notifies=False),
    13: Behaviour(pending_reads=1),
    14: Behaviour(pending_reads=2),
    15: Behaviour(after=DELAY, cancel=CANCEL_IGNORED),
    16: Behaviour("failed", "processing_error", after=DELAY, cancel=CANCEL_IGNORED),
    17: Behaviour(after=DELAY, cancel=CANCEL_EFFECTIVE),
    18: Behaviour("failed", "rejected", start_error=(400, "MISSING_QUERY_STRING_URL_PARAMETER")),
    19: Behaviour("failed", "processing_error", terminal_error=True),
}
_DEFAULT = Behaviour()


@dataclass
class _Transaction:
    reference: str
    amount: Decimal
    behaviour: Behaviour
    created_at: datetime
    request: dict[str, Any]
    status: str = "pending"
    failure_code: str = ""
    reads: int = 0
    cancel_requested: bool = False
    notifications_sent: int = 0
    messages_sent: int = 0


@dataclass(frozen=True)
class FakeNotification:
    """Eén notificatie zoals CCV hem zou afleveren: adres, kale inhoud en koppen."""

    url: str
    body: bytes
    headers: Mapping[str, str]

    @property
    def payload(self) -> dict[str, Any]:
        return dict(json.loads(self.body))


def _b64url(number: int) -> str:
    return base64.urlsafe_b64encode(number.to_bytes(32, "big")).rstrip(b"=").decode()


def _error(status: int, kind: str, message: str, **extra: Any) -> CcvResponse:
    return CcvResponse(status, {"type": kind, "message": message, **extra})


def _receipt(title: str, transaction: _Transaction) -> str:
    """Zelfgemaakte bontekst; lijkt bewust niet op een echte bon."""
    verdict = "AKKOORD" if transaction.status == "success" else "NIET AKKOORD"
    return (
        f"{title}\nNAGEBOOTSTE TERMINAL\nBedrag EUR {transaction.amount:.2f}\n"
        f"Kaart ************0000\nReferentie {transaction.reference}\n{verdict}"
    )


class FakeCcv:
    """Past als ``transport`` in ``CcvClient``. De test bestuurt de klok met ``advance``."""

    def __init__(self, api_key: str, *, start: datetime | None = None) -> None:
        self._authorization = "Basic " + base64.b64encode(f"{api_key}:".encode()).decode()
        self._now = start or timezone.now()
        self._transactions: dict[str, _Transaction] = {}
        # sleutel -> (referentie, vingerafdruk, moment)
        self._idempotency: dict[str, tuple[str, tuple[Any, ...], datetime]] = {}
        self.requests: list[tuple[str, str]] = []
        # Een eigen sleutelpaar per nabootsing: er staat nooit een privésleutel in git.
        self._signing_key = ec.generate_private_key(ec.SECP256R1())
        self._outbox: list[FakeNotification] = []

    def advance(self, delta: timedelta) -> None:
        """Laat de tijd van de nabootsing verstrijken."""
        self._now += delta

    def reference_for(self, idempotency_reference: str) -> str:
        """De transactie achter een sleutel; alleen voor tests (CCV geeft dit niet prijs)."""
        return self._idempotency[idempotency_reference][0]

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
        path = url.split("/api/v1", 1)[-1]
        self.requests.append((method, path))
        if method == "GET" and path == "/notifications/jwk":
            return CcvResponse(200, self.jwk_set())
        if headers.get("Authorization") != self._authorization:
            return _error(401, "process_error", "geen geldige sleutel")
        if method == "GET" and path == "/method":
            # De goedkope aanroep waarmee een sleutel getoetst wordt; de inhoud doet er niet toe.
            return CcvResponse(200, [{"method": "terminal"}])
        if method == "POST" and path == "/payment":
            return self._start(json_body or {}, headers.get("Idempotency-Reference", ""))
        if method == "GET" and path.startswith("/transaction/"):
            return self._read(path.removeprefix("/transaction/"))
        if method == "POST" and path == "/cancel":
            return self._cancel((params or {}).get("reference", ""))
        return _error(404, "input_error", "onbekend pad")

    # --- starten ----------------------------------------------------------------------
    def _start(self, body: dict[str, Any], key: str) -> CcvResponse:
        if body.get("method") not in ("terminal", "softpos"):
            return _error(400, "input_error", "alleen terminal en softpos", field="method")
        try:
            amount = Decimal(str(body.get("amount")))
        except InvalidOperation:
            return _error(400, "input_error", "bedrag ontbreekt of is ongeldig", field="amount")
        if amount != amount.quantize(Decimal("0.01")) or amount <= 0:
            return _error(400, "input_error", "bedrag is ongeldig", field="amount")

        fingerprint = tuple(body.get(name) for name in _FINGERPRINT_FIELDS)
        known = self._idempotency.get(key) if key else None
        if known is not None and self._now - known[2] < IDEMPOTENCY_WINDOW:
            if known[1] != fingerprint:
                return _error(400, "input_error", "sleutel al gebruikt met andere invoer")
            return self._start_response(self._transactions[known[0]])

        behaviour = SIMULATOR.get(int(amount), _DEFAULT) if amount == int(amount) else _DEFAULT
        transaction = _Transaction(
            reference=f"NEP{len(self._transactions) + 1:06d}.1",
            amount=amount,
            behaviour=behaviour,
            created_at=self._now,
            request=dict(body),
        )
        self._transactions[transaction.reference] = transaction
        if key:
            self._idempotency[key] = (transaction.reference, fingerprint, self._now)
        if behaviour.start_error is not None:
            self._finish(transaction)
        else:
            self._notify_message(transaction, "Bied de kaart aan")
        return self._start_response(transaction)

    def _start_response(self, transaction: _Transaction) -> CcvResponse:
        start_error = transaction.behaviour.start_error
        if start_error is not None:
            status, code = start_error
            kind = "input_error" if status == 400 else "unexpected_error"
            return _error(status, kind, code)
        self._settle(transaction, read=False)
        return CcvResponse(200, self._as_body(transaction))

    # --- lezen ------------------------------------------------------------------------
    def _read(self, reference: str) -> CcvResponse:
        transaction = self._transactions.get(reference)
        if transaction is None:
            return _error(404, "input_error", "onbekende referentie")
        self._settle(transaction, read=True)
        return CcvResponse(200, self._as_body(transaction))

    def _settle(self, transaction: _Transaction, *, read: bool) -> None:
        """Zet de eindstatus zodra tijd en aantal statuschecks dat toelaten."""
        if transaction.status != "pending":
            return
        behaviour = transaction.behaviour
        if read:
            transaction.reads += 1
            if transaction.reads <= behaviour.pending_reads:
                return
        elif behaviour.pending_reads or behaviour.after == timedelta(0):
            # Zonder statuscheck wordt alleen een vertraagde uitkomst vanzelf zichtbaar; een
            # directe uitkomst ziet de kassa pas bij lezen (aanname).
            return
        if self._now - transaction.created_at < behaviour.after:
            return
        self._finish(transaction)

    def _finish(self, transaction: _Transaction) -> None:
        behaviour = transaction.behaviour
        if behaviour.cancel == CANCEL_EFFECTIVE and transaction.cancel_requested:
            transaction.status, transaction.failure_code = "failed", "cancelled"
        else:
            transaction.status, transaction.failure_code = behaviour.status, behaviour.failure_code
        if behaviour.start_error is None and behaviour.notifies:
            self._notify_message(
                transaction,
                "Betaling akkoord" if transaction.status == "success" else "Betaling niet akkoord",
            )
            extra = {"newStatus": transaction.status.upper()}
            if transaction.failure_code:
                extra["failureCode"] = transaction.failure_code.upper()
            self._notify(transaction, EVENT_STATUS_CHANGED, extra)

    # --- notificaties -----------------------------------------------------------------
    def jwk_set(self) -> dict[str, Any]:
        """De publieke sleutel waarmee een notificatie te controleren is."""
        numbers = self._signing_key.public_key().public_numbers()
        return {
            "keys": [
                {
                    "kty": "EC",
                    "use": "sig",
                    "alg": "ES256",
                    "crv": "P-256",
                    "kid": KEY_ID,
                    "x": _b64url(numbers.x),
                    "y": _b64url(numbers.y),
                }
            ]
        }

    def sign(self, body: bytes) -> str:
        """Handtekening over de kale inhoud: ECDSA P-256 met SHA-256, R en S aaneen."""
        r, s = decode_dss_signature(self._signing_key.sign(body, ec.ECDSA(hashes.SHA256())))
        return base64.b64encode(r.to_bytes(32, "big") + s.to_bytes(32, "big")).decode()

    def pending_notifications(self) -> list[FakeNotification]:
        """Alle notificaties die CCV intussen verstuurd zou hebben; daarna is de bak leeg."""
        for transaction in self._transactions.values():
            self._settle(transaction, read=False)
        outbox, self._outbox = self._outbox, []
        return outbox

    def _notify_message(self, transaction: _Transaction, message: str) -> None:
        transaction.messages_sent += 1
        self._notify(
            transaction,
            EVENT_TERMINAL_MESSAGE,
            {"message": message, "messageOrderNumber": transaction.messages_sent},
        )

    def _notify(self, transaction: _Transaction, event: str, extra: dict[str, Any]) -> None:
        requested = transaction.request.get("notificationRequests") or []
        url = next((r.get("notificationUrl") for r in requested if r.get("eventType") == event), "")
        if not url:
            return
        transaction.notifications_sent += 1
        body = json.dumps(
            {
                "id": transaction.reference,
                "eventType": event,
                "eventTimestamp": int(self._now.timestamp() * 1000),
                **extra,
                "order": transaction.notifications_sent,
                "attempt": 1,
            }
        ).encode()
        self._outbox.append(
            FakeNotification(
                url=url,
                body=body,
                headers={
                    "Content-Type": "application/json",
                    "Signature": self.sign(body),
                    "JWKkeyId": KEY_ID,
                },
            )
        )

    # --- intrekken --------------------------------------------------------------------
    def _cancel(self, reference: str) -> CcvResponse:
        transaction = self._transactions.get(reference)
        if transaction is None:
            return _error(400, "process_error", "onbekende referentie")
        self._settle(transaction, read=False)
        if transaction.status != "pending" or transaction.behaviour.cancel == CANCEL_REFUSED:
            return _error(400, "process_error", "intrekken geweigerd")
        if transaction.behaviour.cancel == CANCEL_EFFECTIVE:
            transaction.cancel_requested = True
        return CcvResponse(200, None)

    # --- antwoord ---------------------------------------------------------------------
    def _as_body(self, transaction: _Transaction) -> dict[str, Any]:
        request = transaction.request
        details = dict(request.get("details") or {})
        if transaction.status == "success":
            details.update(
                customerReceipt=_receipt("KLANTBON", transaction),
                merchantReceipt=_receipt("WINKELBON", transaction),
                printCustomerReceipt=True,
            )
        elif transaction.status == "failed" and transaction.failure_code != "cancelled":
            # Geweigerd: er is een bon, maar hij wordt niet vanzelf afgedrukt.
            details.update(
                customerReceipt=_receipt("KLANTBON", transaction), printCustomerReceipt=False
            )
        if transaction.status in ("success", "failed"):
            details.update(
                journalReceipt=_receipt("JOURNAALBON", transaction),
                eJournal=_receipt("E-JOURNAAL", transaction).replace("\n", " | "),
                askCustomerIdentification=False,
                askCustomerSignature=False,
                askMerchantSignature=False,
            )
        if transaction.status == "failed" and transaction.behaviour.terminal_error:
            details["terminalError"] = {"failureReason": "TERMINAL_ERROR", "module": "NEP"}
        millis = int(transaction.created_at.timestamp() * 1000)
        body: dict[str, Any] = {
            "reference": transaction.reference,
            "amount": float(transaction.amount),
            "currency": "eur",
            "method": request.get("method") or "terminal",
            "type": "sale",
            "status": transaction.status,
            "created": millis,
            "lastUpdate": int(self._now.timestamp() * 1000),
            "details": details,
        }
        if transaction.failure_code:
            body["failureCode"] = transaction.failure_code
        if request.get("method") == "softpos":
            # Aanname (docs: het antwoord op de start draagt het): ook bij lezen meegegeven.
            body["methodTransactionId"] = f"NEPMTX-{transaction.reference}"
        for name in ("merchantOrderReference", "description", "language"):
            if request.get(name):
                body[name] = request[name]
        return body
