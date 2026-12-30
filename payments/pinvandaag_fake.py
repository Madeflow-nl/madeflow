"""Een nagebootste Pin Vandaag voor tests, achter dezelfde transportnaad (PV_3).

DIT IS EEN AANNAME. Gebouwd uit de openbare documentatie (pinvandaag.nl/rest-api) en het
antwoord van Pin Vandaag van 26 nov 2026, niet uit een proef tegen een echte terminal. De
proef aan een echte terminal (PV_9) legt deze nabootsing ernaast en stelt hem bij.

Gedocumenteerd: de vier aanroepen, de statussen started/pending/success/failed, dat
``ownReference`` niet uniek wordt afgedwongen, dat ``last_transaction`` onze referentie
teruggeeft, de callback zonder handtekening en zonder herhaling, en bij CCV-terminals
hooguit drie keer afbreken en een status die hooguit eens per 30 seconden ververst. Door ons
ingevuld (zie ``docs/features/pinvandaag-pinterminal.md``): dat een tweede start op een
bezette terminal 409 geeft, hoe een onbekende terminal antwoordt, en de vorm van de bonnen.

Een terminal neemt één betaling tegelijk. Scenario's zet een test met de methoden hieronder.

Alleen voor tests: productiecode importeert dit bestand nooit
(``payments/tests_pinvandaag_fake.py`` bewaakt dat).
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from django.utils import timezone

from payments.pinvandaag_client import BASE_URL
from payments.pinvandaag_wire import MAX_CANCELS_CCV, PvResponse, PvTransportError

STATUS_REFRESH = timedelta(seconds=30)
MAX_CANCELS = MAX_CANCELS_CCV

# Wat de start doet: normaal, een time-out nadat de betaling al op de terminal staat, of een
# time-out waarbij hij nooit aankwam.
START_NORMAAL = "normaal"
START_TIMEOUT_AANGEKOMEN = "timeout_aangekomen"
START_TIMEOUT_NIET_AANGEKOMEN = "timeout_niet_aangekomen"


@dataclass
class FakeTransaction:
    transaction_id: str
    terminal_id: str
    amount: int
    own_reference: str
    callback_url: str
    created_at: datetime
    status: str = "started"
    finished_at: datetime | None = None
    cancel_counter: int = 0
    # Zo vaak geeft lezen nog ``pending`` voordat de uitkomst (``outcome``) vastligt.
    pending_reads: int = 0
    outcome: str = "success"
    # Bij een CCV-terminal: de laatst doorgegeven status en wanneer (verversing per 30 s).
    served_status: str = ""
    served_at: datetime | None = None

    @property
    def live(self) -> bool:
        return self.status in {"started", "pending"}

    def as_body(self, status: str | None = None) -> dict[str, Any]:
        shown = status or self.status
        body: dict[str, Any] = {
            "transactionId": self.transaction_id,
            "status": shown,
            "amount": self.amount,
            "own_reference": self.own_reference,
            "created_at": timezone.localtime(self.created_at).strftime("%Y-%m-%d %H:%M:%S"),
            "which_api": "ccv",
            "cancel_counter_ccv": self.cancel_counter,
        }
        if shown == "success":
            body["receipt"] = f"KLANTBON (nagebootst) {self.transaction_id}"
            body["journalReceipt"] = f"JOURNAAL (nagebootst) {self.transaction_id}"
        if shown == "failed":
            body["errorMsg"] = "Betaling afgebroken (nagebootst)"
        return body


@dataclass
class FakePinVandaag:
    """Callable als ``PvTransport``. Houdt per terminal de transacties bij."""

    terminals: set[str] = field(default_factory=lambda: {"PV-TERM-1"})
    api_key: str = "pv-nepsleutel-voor-de-test"  # noqa: S105
    ccv_terminal: bool = True
    # Een afgeronde of nieuwe transactie verschijnt pas na deze tijd in last_transaction.
    last_visible_after: timedelta = timedelta(0)
    # Neemt de terminal een tweede start aan terwijl de eerste loopt? (PV_9 meet het echt.)
    accepts_second_start: bool = False
    drop_callbacks: bool = False
    stop_effective: bool = True
    now: Callable[[], datetime] = timezone.now
    transactions: list[FakeTransaction] = field(default_factory=list)
    callbacks: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    next_start: str = START_NORMAAL
    next_outcome: str = "success"
    next_pending_reads: int = 0
    _ids: Any = field(default_factory=lambda: itertools.count(1001))

    # --- scenario's -------------------------------------------------------------------------

    def local_pin(self, terminal_id: str, amount: int = 500, status: str = "success") -> None:
        """Iemand tikt los een bedrag op de terminal: geen eigen referentie, geen callback."""
        self.transactions.append(
            FakeTransaction(
                transaction_id=f"LOS-{next(self._ids)}",
                terminal_id=terminal_id,
                amount=amount,
                own_reference="",
                callback_url="",
                created_at=self.now(),
                status=status,
                finished_at=self.now(),
            )
        )

    def finish(self, transaction_id: str, status: str = "success") -> None:
        """De klant rondt af (of breekt af) op de terminal; stuurt de callback één keer."""
        transaction = self.get(transaction_id)
        if not transaction.live:
            return
        transaction.status = status
        transaction.finished_at = self.now()
        if transaction.callback_url and not self.drop_callbacks:
            self.callbacks.append(
                (transaction.callback_url, {"transactionId": transaction_id, "status": status})
            )

    def get(self, transaction_id: str) -> FakeTransaction:
        return next(t for t in self.transactions if t.transaction_id == transaction_id)

    def by_reference(self, own_reference: str) -> list[FakeTransaction]:
        return [t for t in self.transactions if t.own_reference == own_reference]

    # --- transport --------------------------------------------------------------------------

    def __call__(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: dict[str, Any] | None,
        timeout: float,
    ) -> PvResponse:
        path = url.removeprefix(BASE_URL)
        body = dict(json_body or {})
        self.calls.append((path, body))
        if method != "POST" or not url.startswith(BASE_URL):
            return PvResponse(404, {"errorMsg": "Onbekende aanroep"})
        if headers.get("X-API-KEY") != self.api_key:
            return PvResponse(401, {"errorMsg": "Invalid API key"})
        terminal_id = str(body.get("terminal_id") or "")
        if terminal_id not in self.terminals:
            return PvResponse(404, {"errorMsg": "Terminal not found"})
        handlers = {
            "/instore/transactions/start": self._start,
            "/instore/transactions/status": self._status,
            "/instore/transactions/stop": self._stop,
            "/instore/transactions/last_transaction": self._last,
        }
        handler = handlers.get(path)
        if handler is None:
            return PvResponse(404, {"errorMsg": "Onbekende aanroep"})
        return handler(terminal_id, body)

    def _live_on(self, terminal_id: str) -> FakeTransaction | None:
        return next(
            (t for t in reversed(self.transactions) if t.terminal_id == terminal_id and t.live),
            None,
        )

    def _start(self, terminal_id: str, body: dict[str, Any]) -> PvResponse:
        scenario, self.next_start = self.next_start, START_NORMAAL
        if scenario == START_TIMEOUT_NIET_AANGEKOMEN:
            raise PvTransportError("ReadTimeout")
        amount = body.get("amount")
        if not isinstance(amount, int) or amount <= 0:
            return PvResponse(400, {"errorMsg": "Invalid amount"})
        if self._live_on(terminal_id) is not None and not self.accepts_second_start:
            return PvResponse(409, {"errorMsg": "Terminal is busy"})
        transaction = FakeTransaction(
            transaction_id=f"PV-{next(self._ids)}",
            terminal_id=terminal_id,
            amount=amount,
            own_reference=str(body.get("ownReference") or ""),
            callback_url=str(body.get("callbackUrl") or ""),
            created_at=self.now(),
            pending_reads=self.next_pending_reads,
            outcome=self.next_outcome,
        )
        self.next_outcome, self.next_pending_reads = "success", 0
        self.transactions.append(transaction)
        if scenario == START_TIMEOUT_AANGEKOMEN:
            raise PvTransportError("ReadTimeout")
        return PvResponse(200, {"transactionId": transaction.transaction_id, "status": "started"})

    def _find(self, terminal_id: str, body: dict[str, Any]) -> FakeTransaction | None:
        transaction_id = str(body.get("transaction_id") or "")
        return next(
            (
                t
                for t in self.transactions
                if t.transaction_id == transaction_id and t.terminal_id == terminal_id
            ),
            None,
        )

    def _status(self, terminal_id: str, body: dict[str, Any]) -> PvResponse:
        transaction = self._find(terminal_id, body)
        if transaction is None:
            return PvResponse(404, {"errorMsg": "Transaction not found"})
        if transaction.live:
            if transaction.pending_reads > 0:
                transaction.pending_reads -= 1
                transaction.status = "pending"
            else:
                self.finish(transaction.transaction_id, transaction.outcome)
        return PvResponse(200, transaction.as_body(self._served(transaction)))

    def _served(self, transaction: FakeTransaction) -> str:
        """Bij een CCV-terminal ververst de status hooguit eens per 30 seconden."""
        now = self.now()
        if (
            self.ccv_terminal
            and transaction.served_at is not None
            and now - transaction.served_at < STATUS_REFRESH
        ):
            return transaction.served_status
        transaction.served_status, transaction.served_at = transaction.status, now
        return transaction.status

    def _stop(self, terminal_id: str, body: dict[str, Any]) -> PvResponse:
        transaction = self._find(terminal_id, body)
        if transaction is None:
            return PvResponse(404, {"errorMsg": "Transaction not found"})
        if self.ccv_terminal and transaction.cancel_counter >= MAX_CANCELS:
            return PvResponse(400, {"errorMsg": "Cancel limit reached"})
        transaction.cancel_counter += 1
        if transaction.live and self.stop_effective:
            self.finish(transaction.transaction_id, "failed")
        return PvResponse(200, transaction.as_body())

    def _last(self, terminal_id: str, body: dict[str, Any]) -> PvResponse:
        grens = self.now() - self.last_visible_after
        zichtbaar = [
            t
            for t in self.transactions
            if t.terminal_id == terminal_id and (t.finished_at or t.created_at) <= grens
        ]
        if not zichtbaar:
            return PvResponse(200, {})
        return PvResponse(200, zichtbaar[-1].as_body())
