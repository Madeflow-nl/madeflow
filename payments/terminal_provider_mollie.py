"""De Mollie-stekker voor de pinterminal (ADR-0020).

Vertaalt tussen Mollie's Point-of-Sale-API en het model van de pinpoging. Beslist
niets: wat er met een uitspraak gebeurt staat boven de naad.

De client komt altijd via ``PaymentService(tenant)``: dat dwingt de eigen Mollie-sleutel
van de tenant af (geen sleutel = ``ImproperlyConfigured``, nooit een platformsleutel).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from mollie.api.error import Error as MollieError
from mollie.api.error import UnprocessableEntityError

from payments.pin_attempt import Verdict
from payments.pin_attempt_log import SOURCE_POLL
from payments.services import PaymentService
from payments.services_terminal import _open_pos_payment_on_terminal
from payments.services_terminal_intent import (
    MOLLIE_IDEMPOTENCY_WINDOW,
    _is_definitive_provider_rejection,
    build_pos_create_body,
    mollie_payment_expired,
)
from payments.terminal_providers import Reading, Submission, TerminalSubmitError

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Order
    from payments.models import MollieTerminal, Payment

# Mollie-status -> uitspraak. Wat hier niet staat (ook ``open`` en ``pending``) is
# ``OPEN``: onbekend telt als levend (ADR-0020, regel 2).
_VERDICT_BY_STATUS = {
    "authorized": Verdict.AUTHORIZED,
    "paid": Verdict.PAID,
    "failed": Verdict.FAILED,
    "canceled": Verdict.CANCELLED,
    "expired": Verdict.EXPIRED,
}


def mollie_verdict(status: str | None) -> Verdict:
    """Vertaal een Mollie-betaalstatus naar een uitspraak."""
    return _VERDICT_BY_STATUS.get(str(status or ""), Verdict.OPEN)


def _mollie_id(payment: Payment) -> str:
    """Het Mollie-kenmerk van deze betaling.

    Raises:
        ValueError: geen kenmerk; de aanroeper had deze stekker niet mogen kiezen.
    """
    mollie_id = payment.mollie_payment_id
    if not mollie_id:
        raise ValueError("Deze betaling heeft geen Mollie-kenmerk.")
    return mollie_id


@dataclass(frozen=True)
class _MollieReading:
    """Wat ``cancel`` nodig heeft uit de lezing: dezelfde sessie en het Mollie-antwoord."""

    service: PaymentService
    payment: Any


class MollieTerminalProvider:
    key = "mollie"
    reference_field = "mollie_payment_id"
    # Mollie's eigen venster voor een Idempotency-Key (één uur), geen kassatimer.
    idempotency_window = MOLLIE_IDEMPOTENCY_WINDOW
    # Bestaand gedrag: een open opdracht is bij Mollie niet in te trekken en verloopt vanzelf;
    # het record wordt lokaal afgesloten (zie ``cancel_orphan_pos_payments``).
    orphan_may_close_locally = True
    # Een pin settelt via de Mollie-uitbetaling, net als een online betaling.
    order_payment_method = "mollie"

    def open_session(self, tenant: Tenant) -> PaymentService:
        """De Mollie-client met de eigen sleutel van de tenant (fail-closed)."""
        return PaymentService(tenant)

    def terminal_occupied(
        self,
        session: PaymentService,
        *,
        tenant: Tenant,
        terminal: MollieTerminal,
        exclude_order: Order,
    ) -> bool:
        """Vraag Mollie of er nog een opdracht open staat op deze terminal."""
        return (
            _open_pos_payment_on_terminal(session, tenant, terminal, exclude_order=exclude_order)
            is not None
        )

    def submit(
        self,
        session: PaymentService,
        *,
        order: Order,
        terminal: MollieTerminal,
        payment: Payment,
        charge: Decimal,
        webhook_url: str,
        key: str,
    ) -> Submission:
        """Maak de POS-betaling aan bij Mollie; eerste call en replay uit één bron.

        Mollie geeft 400 zodra dezelfde sleutel met een afwijkende body terugkomt, dus de
        body komt altijd uit ``build_pos_create_body``. Een 4xx (behalve 408/409/425/429)
        is een bewezen afwijzing; elke andere fout is een onbekende uitkomst.
        """
        body = build_pos_create_body(
            order=order,
            terminal_id=terminal.mollie_terminal_id,
            charge=charge,
            webhook_url=webhook_url,
            payment=payment,
            key=key,
        )
        try:
            mollie_payment = session.client.payments.create(body, idempotency_key=key)
        except MollieError as exc:
            raise TerminalSubmitError(
                str(exc), definitive=_is_definitive_provider_rejection(exc)
            ) from exc
        status = str(getattr(mollie_payment, "status", "") or "")
        verdict = mollie_verdict(status)
        # Een open opdracht voorbij zijn vervaltijd is een zombie: die komt nooit meer op
        # het scherm. Een onbekende status blijft levend (fail-closed tegen een tweede pin).
        if status == "open" and mollie_payment_expired(mollie_payment):
            verdict = Verdict.EXPIRED
        return Submission(
            provider_id=str(mollie_payment.id), verdict=verdict, provider_status=status
        )

    def read(self, tenant: Tenant, payment: Payment) -> Reading:
        """Lees de status bij Mollie.

        Een open opdracht voorbij zijn vervaltijd blijft hier ``OPEN``: die zombies
        ruimen de Mollie-eigen paden op (``close_expired_pos_payment``).

        Raises:
            ImproperlyConfigured: tenant zonder eigen Mollie-sleutel.
            ValueError: betaling zonder Mollie-kenmerk.
            MollieError: lees- of netwerkfout; bubbelt ruw door.
        """
        service = PaymentService(tenant)
        mollie_payment = service.client.payments.get(_mollie_id(payment))
        return Reading(
            verdict=mollie_verdict(mollie_payment.status),
            raw=_MollieReading(service=service, payment=mollie_payment),
        )

    def cancel(self, tenant: Tenant, payment: Payment, reading: Reading) -> bool:
        """Trek de opdracht in als Mollie dat toestaat.

        Voor ``pointofsale`` staat ``is_cancelable`` vanaf seconde nul op False (gemeten
        21 augustus 2026, test- en live-modus): dan volgt geen aanroep en is het antwoord
        ``False``. Een 422 op de ``delete`` is de race waarin de klant net de kaart tikte.

        Raises:
            MollieError: elke andere fout dan 422; bubbelt ruw door.
        """
        raw: _MollieReading = reading.raw
        if not raw.payment.is_cancelable:
            return False
        try:
            raw.service.client.payments.delete(_mollie_id(payment))
        except UnprocessableEntityError:
            return False
        return True

    def refresh(self, tenant: Tenant, payment: Payment) -> None:
        """Laat de Mollie-status landen via het bestaande webhookpad.

        ``process_webhook`` is gedeeld met online betalingen en doet lezen en landen in
        één transactie; daarom loopt Mollie hier niet via ``read``.
        """
        mollie_id = payment.mollie_payment_id
        if not mollie_id:
            return
        PaymentService(tenant=tenant).process_webhook(mollie_id, pin_source=SOURCE_POLL)
