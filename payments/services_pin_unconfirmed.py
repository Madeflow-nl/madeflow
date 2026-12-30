"""Een niet bevestigde pinbetaling afhandelen (CCV_3d).

Zegt de aanbieder dat hij de uitkomst zelf niet weet, dan staat de betaling opzij als
"niet bevestigd" (``Payment.pos_needs_human_at``). Alleen de eigenaar sluit hem af: het
geld is binnen, of het komt niet meer. De kassier kan dit nooit (besluit in
``docs/plans/PLAN_CCV_PINTERMINAL.md``): een kassier die op "gelukt" drukt terwijl er
niet betaald is, kost geld.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import QuerySet

from core.logging import get_logger
from core.models import TenantStaff
from core.services.activity_log import log_activity
from payments.models import MollieTerminal, Payment
from payments.payment_landing import land_pos_verdict
from payments.payment_target import payment_tenant
from payments.pin_attempt import PinAttemptState, Verdict, pin_attempt_state
from payments.pin_attempt_log import SOURCE_OWNER

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser

    from core.models import Tenant

logger = get_logger(__name__)

_POS_METHOD = "pointofsale"
REASON_CONFIRMED = "owner_confirmed"
REASON_WRITTEN_OFF = "owner_written_off"


class UnconfirmedPinError(Exception):
    """De afhandeling is geweigerd; er is niets veranderd."""


def unconfirmed_pin_payments(tenant: Tenant) -> QuerySet[Payment]:
    """De pinbetalingen van deze bakkerij die niet bevestigd zijn, oudste eerst."""
    return (
        Payment.objects.filter(
            order__tenant=tenant,
            method=_POS_METHOD,
            status="pending",
            pos_needs_human_at__isnull=False,
        )
        .select_related("order")
        .order_by("pos_needs_human_at", "pk")
    )


@dataclass(frozen=True)
class UnconfirmedPinRow:
    """Eén rij in de lijst van de eigenaar: de betaling en de naam van de terminal."""

    payment: Payment
    terminal: str


def unconfirmed_pin_rows(tenant: Tenant) -> list[UnconfirmedPinRow]:
    """De lijst voor de eigenaar, oudste eerst, met de terminal erbij (twee queries, geen per rij)."""
    payments = list(unconfirmed_pin_payments(tenant))
    if not payments:
        return []
    terminals = {
        (t.provider, t.mollie_terminal_id): t for t in MollieTerminal.objects.for_tenant(tenant)
    }
    rows = []
    for payment in payments:
        terminal_id = str((payment.metadata or {}).get("terminal_id") or "")
        terminal = terminals.get((payment.pos_provider, terminal_id))
        if terminal is not None and terminal.label:
            naam = f"{terminal.label} ({terminal_id})"
        else:
            naam = terminal_id
        rows.append(UnconfirmedPinRow(payment=payment, terminal=naam))
    return rows


def confirm_unconfirmed_pin(
    payment: Payment, *, actor: AbstractBaseUser | AnonymousUser | None
) -> Payment:
    """De eigenaar bevestigt dat het geld binnen is: de betaling wordt betaald.

    Raises:
        UnconfirmedPinError: geen eigenaar van deze bakkerij, of de betaling is niet (meer)
            niet bevestigd.
    """
    return _handle(payment, actor, Verdict.PAID, REASON_CONFIRMED, "pin_niet_bevestigd_betaald")


def write_off_unconfirmed_pin(
    payment: Payment, *, actor: AbstractBaseUser | AnonymousUser | None
) -> Payment:
    """De eigenaar schrijft de betaling af: er komt geen geld meer, de poging is mislukt.

    Raises:
        UnconfirmedPinError: geen eigenaar van deze bakkerij, of de betaling is niet (meer)
            niet bevestigd.
    """
    return _handle(
        payment, actor, Verdict.FAILED, REASON_WRITTEN_OFF, "pin_niet_bevestigd_afgeschreven"
    )


def _handle(
    payment: Payment,
    actor: AbstractBaseUser | AnonymousUser | None,
    verdict: Verdict,
    reason: str,
    action: str,
) -> Payment:
    """Fail-closed vangnet (ADR-0002 regel 2): rol, bakkerij en toestand hier, niet alleen aan de deur."""
    tenant = payment_tenant(payment)
    if not is_active_owner(actor, tenant):
        logger.warning("pin_unconfirmed_refused_actor", payment_id=payment.pk, tenant=tenant.pk)
        raise UnconfirmedPinError("Alleen de eigenaar kan een niet bevestigde betaling afhandelen.")
    with transaction.atomic():
        locked = Payment.objects.select_for_update(no_key=True).get(pk=payment.pk)
        if (
            locked.method != _POS_METHOD
            or pin_attempt_state(locked) is not PinAttemptState.NEEDS_HUMAN
        ):
            raise UnconfirmedPinError("Deze betaling is niet (meer) niet bevestigd.")
        if not land_pos_verdict(locked, verdict, source=SOURCE_OWNER, detail={"reason": reason}):
            raise UnconfirmedPinError("Deze betaling is niet (meer) niet bevestigd.")
        order = locked.order
        log_activity(
            tenant=tenant,
            actor=actor,
            action=action,
            target_type="payment",
            target_id=locked.pk,
            target_label=str(order.order_number or order.pk) if order else str(locked.pk),
            changes={
                "bedrag": str(locked.amount),
                "status": {"old": "pending", "new": locked.status},
            },
        )
    payment.status = locked.status
    payment.paid_at = locked.paid_at
    return locked


def is_active_owner(actor: AbstractBaseUser | AnonymousUser | None, tenant: Tenant) -> bool:
    """Is deze gebruiker een actieve eigenaar van precies deze bakkerij?"""
    if actor is None or actor.pk is None or not getattr(actor, "is_authenticated", False):
        return False
    staff = TenantStaff.objects.filter(user_id=actor.pk, tenant=tenant, is_active=True).first()
    return staff is not None and staff.has_role(TenantStaff.ROLE_OWNER)
