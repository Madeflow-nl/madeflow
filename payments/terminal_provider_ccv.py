"""De CCV-stekker voor de pinterminal (ADR-0020, CCV_4a).

Vertaalt tussen CCV's Payment API en het model van de pinpoging. Beslist niets: wat er
met een uitspraak gebeurt staat boven de naad.

De client komt altijd via ``client_for_tenant``: dat dwingt de eigen CCV-sleutel van de
bakkerij af (geen sleutel = ``ImproperlyConfigured``, nooit een platformsleutel).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from payments.ccv_client import CcvClient, client_for_tenant
from payments.ccv_wire import CcvError, CcvTransaction
from payments.payment_landing import land_pos_verdict
from payments.pin_attempt import DEAD, MONEY_COMMITTED, Verdict
from payments.pin_attempt_log import SOURCE_POLL
from payments.pin_receipts import ReceiptData, store_pin_receipt
from payments.services_ccv_softpos import (
    deeplink,
    remember_link,
    return_url_for,
    softpos_allowed,
)
from payments.terminal_providers import Reading, Submission, TerminalSubmitError

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Order
    from payments.models import MollieTerminal, Payment

# Pad van de notificatie-ingang op de kassa-host (``kassa/urls.py`` gebruikt dezelfde
# constante). Het adres dat CCV krijgt staat op dezelfde host als de webhook van de kassa.
NOTIFICATION_PATH = "/api/payments/ccv/notification/"


def notification_url_for(webhook_url: str) -> str:
    """Het notificatie-adres op de host van de kassa, of leeg als dat geen https is.

    CCV levert alleen af op https. Zonder adres vraagt de stekker geen notificaties aan en
    is de statuscheck het enige kanaal.
    """
    parts = urlsplit(webhook_url)
    if parts.scheme != "https" or not parts.netloc:
        return ""
    return f"https://{parts.netloc}{NOTIFICATION_PATH}"


# CCV-status -> uitspraak. Wat hier niet staat (ook ``pending``) is ``OPEN``: onbekend telt
# als levend (ADR-0020, regel 2). ``failed`` wordt hieronder verfijnd met de faalcode.
_VERDICT_BY_STATUS = {
    "success": Verdict.PAID,
    "failed": Verdict.FAILED,
    "manualintervention": Verdict.NEEDS_HUMAN,
}
_VERDICT_BY_FAILURE_CODE = {
    "cancelled": Verdict.CANCELLED,
    "expired": Verdict.EXPIRED,
}


def ccv_verdict(status: str, failure_code: str = "") -> Verdict:
    """Vertaal een CCV-status (met faalcode) naar een uitspraak."""
    verdict = _VERDICT_BY_STATUS.get(status, Verdict.OPEN)
    if verdict is Verdict.FAILED:
        return _VERDICT_BY_FAILURE_CODE.get(failure_code, Verdict.FAILED)
    return verdict


def _reference(payment: Payment) -> str:
    """Het CCV-kenmerk van deze betaling.

    Raises:
        ValueError: geen kenmerk; de aanroeper had deze stekker niet mogen kiezen.
    """
    if not payment.pos_reference:
        raise ValueError("Deze betaling heeft geen CCV-kenmerk.")
    return payment.pos_reference


@dataclass(frozen=True)
class _CcvReading:
    """Wat ``cancel`` nodig heeft uit de lezing: dezelfde client en het antwoord van CCV."""

    client: CcvClient
    transaction: CcvTransaction


class CcvTerminalProvider:
    key = "ccv"
    reference_field = "pos_reference"
    # CCV's eigen venster voor de kop Idempotency-Reference (24 uur), geen kassatimer.
    idempotency_window = timedelta(hours=24)
    # De klant kan op de terminal nog betalen nadat de kassa iets anders deed: nooit lokaal
    # afsluiten. De pin gaat opzij en de opruimtaak haalt de echte uitkomst op.
    orphan_may_close_locally = False
    # Eigen betaalwijze: dit geld komt niet via de Mollie-uitbetaling binnen.
    order_payment_method = "ccv"

    def open_session(self, tenant: Tenant) -> CcvClient:
        """De CCV-client met de eigen sleutel van de bakkerij (fail-closed)."""
        return client_for_tenant(tenant)

    def terminal_occupied(
        self,
        session: CcvClient,
        *,
        tenant: Tenant,
        terminal: MollieTerminal,
        exclude_order: Order,
    ) -> bool:
        """CCV kan dit niet navragen; "bezet" komt uit het antwoord op het versturen."""
        return False

    def submit(
        self,
        session: CcvClient,
        *,
        order: Order,
        terminal: MollieTerminal,
        payment: Payment,
        charge: Decimal,
        webhook_url: str,
        key: str,
    ) -> Submission:
        """Start de betaling op de terminal; met dezelfde ``key`` is dit een replay.

        Definitief of onzeker komt van de client (``CcvError.definitive``): een bezette
        terminal en foute invoer zijn bewezen afgewezen, een time-out of serverfout niet.
        Vraagt notificaties aan op de host van de kassa (statuswijziging, terminalmelding).
        """
        if terminal.softpos:
            return self._submit_softpos(
                session,
                order=order,
                terminal=terminal,
                payment=payment,
                charge=charge,
                webhook_url=webhook_url,
                key=key,
            )
        try:
            transaction = session.start_terminal_payment(
                amount=charge,
                idempotency_reference=key,
                terminal_id=terminal.mollie_terminal_id,
                management_system_id=terminal.management_system_id,
                ip=terminal.ip,
                port=terminal.port,
                merchant_order_reference=str(order.order_number or order.pk),
                notification_url=notification_url_for(webhook_url),
            )
        except CcvError as exc:
            raise TerminalSubmitError(str(exc), definitive=exc.definitive, busy=exc.busy) from exc
        return Submission(
            provider_id=transaction.reference,
            verdict=ccv_verdict(transaction.status, transaction.failure_code),
            provider_status=transaction.status,
        )

    def _submit_softpos(
        self,
        session: CcvClient,
        *,
        order: Order,
        terminal: MollieTerminal,
        payment: Payment,
        charge: Decimal,
        webhook_url: str,
        key: str,
    ) -> Submission:
        """Tap to Pay (C17): start bij CCV met ``method: softpos`` en bewaar de deeplink.

        Dicht zolang ``CCV_SOFTPOS_ALLOWED`` uit staat: dan bewezen afgewezen, er gaat niets
        naar CCV. De uitkomst leest de kassa daarna gewoon bij CCV (``read``).
        """
        if not softpos_allowed():
            raise TerminalSubmitError("Tap to Pay staat nog uit.", definitive=True)
        try:
            transaction = session.start_softpos_payment(
                amount=charge,
                idempotency_reference=key,
                terminal_id=terminal.mollie_terminal_id,
                merchant_order_reference=str(order.order_number or order.pk),
                notification_url=notification_url_for(webhook_url),
            )
        except CcvError as exc:
            raise TerminalSubmitError(str(exc), definitive=exc.definitive, busy=exc.busy) from exc
        remember_link(
            payment,
            deeplink(transaction.method_transaction_id, return_url_for(webhook_url, order.pk)),
        )
        return Submission(
            provider_id=transaction.reference,
            verdict=ccv_verdict(transaction.status, transaction.failure_code),
            provider_status=transaction.status,
        )

    def read(self, tenant: Tenant, payment: Payment) -> Reading:
        """Lees de status bij CCV. Muteert de betaling niet.

        Bij een einduitspraak worden de bonnen uit het antwoord bewaard (één keer per
        betaling); dat kan het lezen nooit breken.

        Raises:
            ImproperlyConfigured: bakkerij zonder eigen CCV-sleutel.
            ValueError: betaling zonder CCV-kenmerk.
            CcvError: lees- of netwerkfout; bubbelt ruw door.
        """
        client = client_for_tenant(tenant)
        transaction = client.get_transaction(_reference(payment))
        verdict = ccv_verdict(transaction.status, transaction.failure_code)
        if verdict in MONEY_COMMITTED or verdict in DEAD:
            store_pin_receipt(
                tenant=tenant,
                payment=payment,
                provider=self.key,
                reference=transaction.reference,
                data=ReceiptData(
                    customer_receipt=transaction.customer_receipt,
                    merchant_receipt=transaction.merchant_receipt,
                    journal_receipt=transaction.journal_receipt,
                    e_journal=transaction.e_journal,
                    print_customer_receipt=transaction.print_customer_receipt,
                    ask_customer_identification=transaction.ask_customer_identification,
                    ask_customer_signature=transaction.ask_customer_signature,
                    ask_merchant_signature=transaction.ask_merchant_signature,
                ),
            )
        return Reading(
            verdict=verdict,
            raw=_CcvReading(client=client, transaction=transaction),
        )

    def cancel(self, tenant: Tenant, payment: Payment, reading: Reading) -> bool:
        """Eén poging tot intrekken, daarna opnieuw lezen. Alleen waar bij bewezen intrekking.

        Dat CCV de intrekking toestaat bewijst niets (ADR-0020, regel 5): de terminal kan
        de betaling alsnog afmaken. Alleen een gelezen status "ingetrokken" telt.

        Raises:
            CcvError: het intrekken of het teruglezen gaf geen bruikbaar antwoord.
        """
        raw: _CcvReading = reading.raw
        reference = _reference(payment)
        if not raw.client.cancel(reference):
            return False
        after = raw.client.get_transaction(reference)
        return ccv_verdict(after.status, after.failure_code) is Verdict.CANCELLED

    def refresh(self, tenant: Tenant, payment: Payment) -> None:
        """Haal de uitspraak op en laat hem landen (``land_pos_verdict``)."""
        if not payment.pos_reference:
            return
        reading = self.read(tenant, payment)
        land_pos_verdict(payment, reading.verdict, source=SOURCE_POLL)
