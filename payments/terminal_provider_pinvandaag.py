"""De Pin Vandaag-stekker voor de pinterminal (ADR-0020, PV_5a).

Vertaalt tussen Pin Vandaag's REST API v2 en het model van de pinpoging. Beslist niets: wat
er met een uitspraak gebeurt staat boven de naad.

De client komt altijd via ``client_for_tenant``: dat dwingt de eigen sleutel van de bakkerij
af en houdt het slot ``PINVANDAAG_LIVE_ALLOWED`` dicht tot het open mag.

Twee verschillen met CCV (docs/features/pinvandaag-pinterminal.md):
- Geen idempotentie: ``ownReference`` is onze sleutel, maar Pin Vandaag weigert een dubbele
  niet. De stekker herhaalt dus nooit een start.
- De callback is niet ondertekend. Elke betaling krijgt een eigen geheim in het
  callback-adres; alleen de hash staat op de betaling.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from payments.payment_landing import land_pos_verdict
from payments.pin_attempt import DEAD, MONEY_COMMITTED, Verdict
from payments.pin_attempt_log import SOURCE_POLL
from payments.pin_receipts import ReceiptData, store_pin_receipt
from payments.pinvandaag_client import PinVandaagClient, client_for_tenant
from payments.pinvandaag_wire import MAX_CANCELS_CCV, PinVandaagError, PvTransaction
from payments.terminal_providers import (
    AMBIGUOUS_CHECK_LAST,
    Reading,
    Resolution,
    Submission,
    TerminalSubmitError,
)

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Order
    from payments.models import MollieTerminal, Payment

# Pad van de callback-ingang op de kassa-host (``kassa/urls.py`` gebruikt dezelfde constante).
CALLBACK_PATH = "/api/payments/pinvandaag/callback/"

# Pin Vandaag-status -> uitspraak. Wat hier niet staat (started, pending, onbekend) is
# ``OPEN``: onbekend telt als levend (ADR-0020, regel 2).
_VERDICT_BY_STATUS = {
    "success": Verdict.PAID,
    "failed": Verdict.FAILED,
}


def pinvandaag_verdict(status: str) -> Verdict:
    """Vertaal een Pin Vandaag-status naar een uitspraak."""
    return _VERDICT_BY_STATUS.get(status, Verdict.OPEN)


def callback_secret_hash(secret: str) -> str:
    """De hash waaronder een callback-geheim op de betaling staat."""
    return hashlib.sha256(secret.encode()).hexdigest()


def callback_url_for(webhook_url: str, secret: str) -> str:
    """Het callback-adres op de host van de kassa, of leeg als dat geen https is."""
    parts = urlsplit(webhook_url)
    if parts.scheme != "https" or not parts.netloc:
        return ""
    return f"https://{parts.netloc}{CALLBACK_PATH}{secret}/"


def _transaction_id(payment: Payment) -> str:
    """Het Pin Vandaag-kenmerk van deze betaling.

    Raises:
        ValueError: geen kenmerk; de aanroeper had deze stekker niet mogen kiezen.
    """
    if not payment.pos_reference:
        raise ValueError("Deze betaling heeft geen Pin Vandaag-kenmerk.")
    return payment.pos_reference


def _terminal_id(payment: Payment) -> str:
    """De terminal waarop deze betaling loopt; Pin Vandaag vraagt hem bij elke aanroep.

    Raises:
        ValueError: de reservering legde geen terminal vast.
    """
    terminal_id = str((payment.metadata or {}).get("terminal_id") or "")
    if not terminal_id:
        raise ValueError("Deze betaling heeft geen terminal.")
    return terminal_id


@dataclass(frozen=True)
class _PvReading:
    """Wat ``cancel`` nodig heeft uit de lezing: dezelfde client en het antwoord."""

    client: PinVandaagClient
    transaction: PvTransaction


class PinVandaagTerminalProvider:
    key = "pinvandaag"
    reference_field = "pos_reference"
    # Pin Vandaag kent geen idempotentievenster. Dit is daarom géén herstelgrens: een onzekere
    # start wordt niet op leeftijd afgewezen maar opgehelderd via de laatste transactie
    # (PV_5b). 24 uur zodat geen bestaande code hem als korte vervaltijd leest.
    idempotency_window = timedelta(hours=24)
    # De klant kan op de terminal nog betalen nadat de kassa iets anders deed: nooit lokaal
    # afsluiten. De pin gaat opzij en de opruimtaak haalt de echte uitkomst op.
    orphan_may_close_locally = False
    # Dezelfde betaalwijze als CCV ("Pin (extern)"): het geld komt buiten Mollie om binnen
    # (besluit 26 nov 2026, PLAN_PINVANDAAG_PINTERMINAL).
    order_payment_method = "ccv"
    # Geen idempotentie: een onzekere start eerst ophelderen via de laatste transactie op de
    # terminal, niet blind herhalen en niet op leeftijd afwijzen (PV_5b).
    ambiguous_policy = AMBIGUOUS_CHECK_LAST

    def open_session(self, tenant: Tenant) -> PinVandaagClient:
        """De client met de eigen sleutel van de bakkerij (fail-closed, met slot)."""
        return client_for_tenant(tenant)

    def terminal_occupied(
        self,
        session: PinVandaagClient,
        *,
        tenant: Tenant,
        terminal: MollieTerminal,
        exclude_order: Order,
    ) -> bool:
        """Niet apart navragen: "bezet" komt uit het antwoord op de start (409).

        Een lopende MadeFlow-pin op deze terminal houdt het terminalslot van
        ``reserve_pos_intent`` al tegen; een losse pin op het apparaat zelf meldt Pin
        Vandaag bij de start.
        """
        return False

    def submit(
        self,
        session: PinVandaagClient,
        *,
        order: Order,
        terminal: MollieTerminal,
        payment: Payment,
        charge: Decimal,
        webhook_url: str,
        key: str,
    ) -> Submission:
        """Start de betaling op de terminal, met ``key`` als eigen referentie.

        Er is geen replay: Pin Vandaag kent geen idempotentie. Het callback-geheim wordt
        vóór de start vastgelegd (alleen de hash), zodat een snelle callback zijn betaling
        al vindt.
        """
        from payments.models import Payment as PaymentModel

        secret = secrets.token_urlsafe(32)
        PaymentModel.objects.filter(pk=payment.pk).update(
            pos_callback_secret_hash=callback_secret_hash(secret)
        )
        try:
            transaction = session.start(
                terminal_id=terminal.mollie_terminal_id,
                amount=charge,
                own_reference=key,
                callback_url=callback_url_for(webhook_url, secret),
            )
        except PinVandaagError as exc:
            raise TerminalSubmitError(str(exc), definitive=exc.definitive, busy=exc.busy) from exc
        return Submission(
            provider_id=transaction.transaction_id,
            verdict=pinvandaag_verdict(transaction.status),
            provider_status=transaction.status,
        )

    def resolve_ambiguous(
        self, session: PinVandaagClient, *, intent: Payment, terminal: MollieTerminal
    ) -> Resolution:
        """Staat de onzekere opdracht als laatste transactie op de terminal?

        Pin Vandaag kan niet zoeken op onze referentie; ``last_transaction`` geeft alleen de
        laatste. Omdat een terminal één betaling tegelijk neemt en de kassa daar niets
        anders startte, is dat de onze of een andere. Exacte vergelijking op de sleutel.

        Raises:
            TerminalSubmitError: geen of geen leesbaar antwoord (onzeker, nooit "niet gevonden").
        """
        key = str(intent.idempotency_key or "")
        try:
            last = session.last_transaction(terminal_id=terminal.mollie_terminal_id)
        except PinVandaagError as exc:
            raise TerminalSubmitError(str(exc), definitive=False) from exc
        if last is None or not key or last.own_reference != key or not last.transaction_id:
            return Resolution()
        return Resolution(
            provider_id=last.transaction_id,
            verdict=pinvandaag_verdict(last.status),
            provider_status=last.status,
        )

    def read(self, tenant: Tenant, payment: Payment) -> Reading:
        """Lees de status bij Pin Vandaag. Muteert de betaling niet.

        Bij een einduitspraak worden de bonnen uit het antwoord bewaard (één keer per
        betaling); dat kan het lezen nooit breken.

        Raises:
            ImproperlyConfigured: geen eigen sleutel, of het slot is dicht.
            ValueError: betaling zonder kenmerk of zonder terminal.
            PinVandaagError: lees- of netwerkfout; bubbelt ruw door.
        """
        client = client_for_tenant(tenant)
        transaction = client.status(
            terminal_id=_terminal_id(payment), transaction_id=_transaction_id(payment)
        )
        verdict = pinvandaag_verdict(transaction.status)
        if verdict in MONEY_COMMITTED or verdict in DEAD:
            store_pin_receipt(
                tenant=tenant,
                payment=payment,
                provider=self.key,
                reference=transaction.transaction_id or payment.pos_reference,
                data=ReceiptData(
                    customer_receipt=transaction.receipt,
                    journal_receipt=transaction.journal_receipt,
                ),
            )
        return Reading(verdict=verdict, raw=_PvReading(client=client, transaction=transaction))

    def cancel(self, tenant: Tenant, payment: Payment, reading: Reading) -> bool:
        """Eén keer afbreken, daarna opnieuw lezen. Alleen waar als de terminal "failed" meldt.

        Dat Pin Vandaag de stop aanneemt bewijst niets (ADR-0020, regel 5): de klant kan net
        betaald hebben. Bij een CCV-terminal mag een transactie hooguit drie keer afgebroken
        worden; daarna probeert de stekker het niet meer.

        Raises:
            PinVandaagError: het afbreken of het teruglezen gaf geen bruikbaar antwoord.
        """
        raw: _PvReading = reading.raw
        if (raw.transaction.cancel_counter or 0) >= MAX_CANCELS_CCV:
            return False
        terminal_id, transaction_id = _terminal_id(payment), _transaction_id(payment)
        try:
            raw.client.stop(terminal_id=terminal_id, transaction_id=transaction_id)
        except PinVandaagError as exc:
            if exc.definitive:
                return False
            raise
        after = raw.client.status(terminal_id=terminal_id, transaction_id=transaction_id)
        return pinvandaag_verdict(after.status) is Verdict.FAILED

    def refresh(self, tenant: Tenant, payment: Payment) -> None:
        """Haal de uitspraak op en laat hem landen (``land_pos_verdict``)."""
        if not payment.pos_reference:
            return
        reading = self.read(tenant, payment)
        land_pos_verdict(payment, reading.verdict, source=SOURCE_POLL)
