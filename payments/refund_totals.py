"""Gelddekking over alle betalingen en terugstortingen van een order."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import transaction
from django.db.models import Sum, prefetch_related_objects
from django.utils import timezone

from orders.models import Order
from payments.models import Payment, Refund


def remaining_payment_refund(payment: Payment) -> Decimal:
    refunded = payment.refunds.filter(status=Refund.STATUS_REFUNDED).aggregate(total=Sum("amount"))[
        "total"
    ] or Decimal("0")
    return max(Decimal("0"), payment.amount - refunded)


#: Bestellingen waarop een NIEUWE terugbetaling mag starten. De bestelling is dan
#: van tafel, dus het geld hoort terug. Op een lopende of afgeronde bestelling is
#: dat geld de tegenprestatie voor brood dat de klant heeft meegekregen; daar hoort
#: geen terugstort-knop. `docs/features/mollie-refund.md` beloofde deze grens al
#: ("beschikbaar na annulering"), maar hij stond nergens in de code.
REFUNDABLE_ORDER_STATUSES = frozenset({"cancelled", "refunded"})


def refundable_payments(order: Order) -> list[Payment]:
    payments = [p for p in order.payments.all() if p.status == "paid" and p.mollie_payment_id]
    prefetch_related_objects(payments, "refunds")
    return payments


def _payment_refund_state(
    payment: Payment,
) -> tuple[Decimal, Decimal, list[Refund], list[Refund], dict[str, Any] | None]:
    """Terug, nog open, lopend, mislukt en laatste fout voor één betaling.

    Een refund van een creditfactuur telt wel mee in wat er al terug is, maar zijn
    status hoort bij de creditfactuur, niet bij de bestelling.
    """
    refunds = list(payment.refunds.all())
    paid_back = sum((r.amount for r in refunds if r.status == Refund.STATUS_REFUNDED), Decimal("0"))
    outstanding = max(Decimal("0"), payment.amount - paid_back)
    own = [r for r in refunds if r.credit_note_id is None]
    pending = [r for r in own if r.status not in Refund.TERMINAL_STATUSES]
    if not outstanding or pending:
        return paid_back, outstanding, pending, [], None
    failed = [r for r in own if r.status in (Refund.STATUS_FAILED, Refund.STATUS_CANCELED)]
    error = (payment.metadata or {}).get("last_refund_error")
    valid_error = error if isinstance(error, dict) and error.get("message") else None
    return paid_back, outstanding, pending, failed, valid_error


def refund_summary(order: Order) -> dict[str, Any]:
    """Gedeelde status en bedragen voor detail, retry en annuleringsmail."""
    payments = refundable_payments(order)
    remaining = Decimal("0")
    completed = Decimal("0")
    active: list[Refund] = []
    failed: list[Refund] = []
    errors: list[dict[str, Any]] = []
    for payment in payments:
        paid_back, outstanding, pending, payment_failed, error = _payment_refund_state(payment)
        completed += paid_back
        remaining += outstanding
        active.extend(pending)
        failed.extend(payment_failed)
        if error:
            errors.append(error)
    latest = next(iter(failed or active), None)
    pending_amount = sum((r.amount for r in active), Decimal("0"))
    # Lopende credit-refunds zijn geen terugbetaling van de bestelling, maar het geld
    # gaat wel al terug: niet nog eens als "opnieuw te proberen" bedrag tonen.
    credit_in_flight = Refund.objects.filter(
        payment__in=payments, credit_note__isnull=False
    ).exclude(status__in=Refund.TERMINAL_STATUSES).aggregate(total=Sum("amount"))[
        "total"
    ] or Decimal(
        "0"
    )
    may_start_refund = order.status in REFUNDABLE_ORDER_STATUSES
    return {
        "has_paid_payment": bool(payments),
        "may_start_refund": may_start_refund,
        # Of het terugbetaal-blok uberhaupt op het scherm hoort: alleen als er iets
        # te melden is (een lopende, mislukte of voltooide terugbetaling) of iets te
        # doen valt. Zonder deze vlag stond er op elke betaalde bestelling een
        # terugstort-knop, ook op eentje die de klant gewoon had opgehaald.
        "show_refund_block": bool(payments)
        and (latest is not None or order.refunded_at is not None or may_start_refund),
        "paid_amount": sum((p.amount for p in payments), Decimal("0")),
        "refunded_at": order.refunded_at,
        "last_error": errors[0] if errors else None,
        "latest_refund": latest,
        "remaining": remaining,
        "completed": completed,
        "pending_amount": pending_amount,
        "retryable_amount": max(Decimal("0"), remaining - pending_amount - credit_in_flight),
        "requested_amount": completed + pending_amount,
    }


@transaction.atomic
def confirm_order_refunded(order: Order) -> None:
    """Pas volledig teruggestort wanneer alle betaalde bedragen gedekt zijn."""
    locked = Order.objects.select_for_update().get(pk=order.pk, tenant=order.tenant)
    paid = locked.payments.filter(status="paid").aggregate(total=Sum("amount"))["total"] or Decimal(
        "0"
    )
    refunded = Refund.objects.filter(
        payment__order=locked, status=Refund.STATUS_REFUNDED
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    if paid > 0 and refunded >= paid and locked.refunded_at is None:
        locked.refunded_at = timezone.now()
        locked.save(update_fields=["refunded_at", "updated_at"])
    order.refunded_at = locked.refunded_at
    # audit: geen gebruikersactie - status volgt bevestigde providerrefunds
