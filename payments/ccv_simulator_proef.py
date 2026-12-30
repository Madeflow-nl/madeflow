"""Simulatorproef voor CCV (CCV_11): gedraagt de echte simulator zich zoals onze nabootsing?

Alles in blok A en B is gebouwd tegen ``payments/ccv_fake.py``, en die is een aanname. Deze
module draait per simulatorbedrag dezelfde reeks aanroepen tegen een client (de echte CCV met
een testsleutel, of de nabootsing) en legt vast wat er gebeurde. ``compare`` wijst per veld
aan waar de twee uiteenlopen; elk verschil gaat terug in de nabootsing en de stekker.

Er wordt niets in de database geschreven en er landt geen betaling: de proef praat alleen
met de client. Het commando (``manage.py ccv_simulator_proef``) bewaakt dat de sleutel een
testsleutel is.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from payments.ccv_client import CcvClient
from payments.ccv_fake import SIMULATOR, FakeCcv
from payments.ccv_wire import CcvError, CcvTransaction
from payments.pin_attempt import Verdict
from payments.terminal_provider_ccv import ccv_verdict

# Een gewoon bedrag (direct gelukt) naast elk bedrag met eigen gedrag.
PLAIN_AMOUNT = 20
ALL_AMOUNTS: tuple[int, ...] = (*sorted(SIMULATOR), PLAIN_AMOUNT)
# Bij deze bedragen gaat het om afbreken: alleen hier wordt intrekken geprobeerd.
CANCEL_AMOUNTS: tuple[int, ...] = (15, 16, 17)

DEFAULT_POLL_SECONDS = 2
DEFAULT_MAX_SECONDS = 90
# Vanaf zoveel seconden noemen we een uitkomst "vertraagd". De simulator wacht tien seconden;
# een directe uitkomst is er na de eerste statuscheck.
_DELAYED_FROM_SECONDS = 5
_RECEIPT_FIELDS = ("customer_receipt", "merchant_receipt", "journal_receipt", "e_journal")
# De velden waarop echt en nagebootst gelijk moeten zijn. Duur en aantal statuschecks horen
# daar niet bij: die hangen af van de verbinding, niet van het gedrag.
COMPARED_FIELDS = (
    "start",
    "final_status",
    "failure_code",
    "delayed",
    "timed_out",
    "cancel",
    "replay_same_reference",
    "receipts",
    "print_customer_receipt",
    "terminal_error",
)


@dataclass(frozen=True)
class Observation:
    """Wat één simulatorbedrag liet zien."""

    amount: int
    # "accepted", "http_<status>" of "no_answer".
    start: str = ""
    final_status: str = ""
    failure_code: str = ""
    seconds: int = 0
    reads: int = 0
    delayed: bool = False
    timed_out: bool = False
    # "" (niet geprobeerd), "allowed", "refused" of "error".
    cancel: str = ""
    # Gaf dezelfde sleutel dezelfde transactie terug? ``None`` = niet te toetsen.
    replay_same_reference: bool | None = None
    receipts: tuple[str, ...] = ()
    print_customer_receipt: bool = False
    terminal_error: bool = False


@dataclass(frozen=True)
class Difference:
    """Eén veld waarop de echte simulator afwijkt van de nabootsing."""

    amount: int
    field: str
    real: str
    fake: str


def _is_open(transaction: CcvTransaction) -> bool:
    return ccv_verdict(transaction.status, transaction.failure_code) is Verdict.OPEN


def run_case(
    client: CcvClient,
    amount: int,
    *,
    terminal_id: str,
    management_system_id: str = "",
    wait: Callable[[int], None],
    poll_seconds: int = DEFAULT_POLL_SECONDS,
    max_seconds: int = DEFAULT_MAX_SECONDS,
) -> Observation:
    """Draai één simulatorbedrag: starten, sleutel herhalen, zo nodig afbreken, uitkomst lezen.

    ``wait`` laat de tijd lopen (echt: slapen; nagebootst: de klok van de nabootsing
    vooruitzetten). Een fout van CCV wordt een waarneming, geen uitzondering: de proef moet
    elk bedrag afmaken.
    """
    key = str(uuid4())

    def start() -> CcvTransaction:
        return client.start_terminal_payment(
            amount=Decimal(amount),
            idempotency_reference=key,
            terminal_id=terminal_id,
            management_system_id=management_system_id,
        )

    try:
        transaction = start()
    except CcvError as exc:
        seen = Observation(
            amount=amount,
            start=f"http_{exc.status_code}" if exc.status_code else "no_answer",
            failure_code=exc.failure_code,
        )
        if not exc.transaction_reference:
            return seen
        try:
            after = client.get_transaction(exc.transaction_reference)
        except CcvError:
            return seen
        return _with_outcome(seen, after, seconds=0, reads=1, timed_out=False)

    try:
        replay: bool | None = start().reference == transaction.reference
    except CcvError:
        replay = False

    cancel = ""
    if amount in CANCEL_AMOUNTS:
        try:
            cancel = "allowed" if client.cancel(transaction.reference) else "refused"
        except CcvError:
            cancel = "error"

    seconds = 0
    reads = 0
    while True:
        try:
            transaction = client.get_transaction(transaction.reference)
            reads += 1
        except CcvError:
            pass  # geen antwoord is geen uitkomst; de volgende ronde leest opnieuw
        if not _is_open(transaction) or seconds >= max_seconds:
            break
        wait(poll_seconds)
        seconds += poll_seconds
    seen = Observation(amount=amount, start="accepted", cancel=cancel, replay_same_reference=replay)
    return _with_outcome(
        seen, transaction, seconds=seconds, reads=reads, timed_out=_is_open(transaction)
    )


def _with_outcome(
    seen: Observation, transaction: CcvTransaction, *, seconds: int, reads: int, timed_out: bool
) -> Observation:
    return Observation(
        amount=seen.amount,
        start=seen.start,
        final_status=transaction.status,
        failure_code=transaction.failure_code or seen.failure_code,
        seconds=seconds,
        reads=reads,
        delayed=seconds >= _DELAYED_FROM_SECONDS,
        timed_out=timed_out,
        cancel=seen.cancel,
        replay_same_reference=seen.replay_same_reference,
        receipts=tuple(name for name in _RECEIPT_FIELDS if getattr(transaction, name)),
        print_customer_receipt=transaction.print_customer_receipt,
        terminal_error=bool(transaction.terminal_error),
    )


def observe_fake(amount: int) -> Observation:
    """Hetzelfde bedrag tegen een verse nabootsing; de tijd loopt op de klok van de nabootsing."""
    key = "t_nabootsing"
    fake = FakeCcv(key, start=datetime(2026, 1, 1, tzinfo=UTC))
    return run_case(
        CcvClient(key, transport=fake),
        amount,
        terminal_id="T-PROEF",
        wait=lambda seconds: fake.advance(timedelta(seconds=seconds)),
    )


def _shown(value: object) -> str:
    if isinstance(value, tuple):
        return ", ".join(sorted(value))
    return "" if value is None else str(value)


def compare(real: Observation, fake: Observation) -> list[Difference]:
    """De velden waarop de echte simulator afwijkt van de nabootsing, in vaste volgorde."""
    return [
        Difference(real.amount, name, _shown(getattr(real, name)), _shown(getattr(fake, name)))
        for name in COMPARED_FIELDS
        if getattr(real, name) != getattr(fake, name)
    ]
