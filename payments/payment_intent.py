"""Provider-neutraal protocol voor lokaal gereserveerde betaalintenties."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import IntegrityError, transaction

from payments.models import Payment

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Invoice, Order


class PaymentIntentConflict(ValueError):
    """De sleutel, tenant of het betaaldoel botst met een bestaande intentie."""


class PaymentIntentAlreadyFailed(PaymentIntentConflict):
    """De sleutel hoort bij een poging die de provider al terminaal liet mislukken."""


# Lokale eindstatussen waarna dezelfde sleutel nooit meer een levende poging is
# (BTR-2026-0008): de webhook zet ``status`` op de providerstatus maar laat
# ``provider_creation_status`` op ``submitted`` staan, dus alleen op die laatste
# kijken liet een mislukte incasso eeuwig als ``pending_exists`` terugkomen.
TERMINAL_FAILURE_STATUSES = ("failed", "cancelled", "expired")


@dataclass(frozen=True)
class PaymentIntentReservation:
    payment: Payment
    created: bool


@dataclass(frozen=True)
class PaymentIntentPreflight:
    legacy_key_collisions: int
    tenant_binding_mismatches: int


def payment_intent_preflight() -> PaymentIntentPreflight:
    """Tel bestaande conflicten zonder sleutels of klantdata te rapporteren."""
    seen: set[tuple[int, str]] = set()
    collisions = 0
    mismatches = 0
    rows = Payment.objects.exclude(idempotency_key__in=(None, "")).values_list(
        "intent_tenant_id",
        "order__tenant_id",
        "invoice__tenant_id",
        "idempotency_key",
        "provider_creation_status",
    )
    for tenant_id, order_tenant_id, invoice_tenant_id, key, creation_status in rows:
        target_tenant_id = order_tenant_id or invoice_tenant_id
        assert target_tenant_id is not None
        assert key is not None
        if creation_status:
            mismatches += int(tenant_id != target_tenant_id)
            continue
        marker = (target_tenant_id, key)
        if marker in seen:
            collisions += 1
        seen.add(marker)
    return PaymentIntentPreflight(collisions, mismatches)


def reserve_payment_intent(
    *,
    tenant: Tenant,
    amount: Decimal,
    method: str,
    idempotency_key: str,
    order: Order | None = None,
    invoice: Invoice | None = None,
) -> PaymentIntentReservation:
    """Reserveer vóór de providercall, of adopteer exact dezelfde poging."""
    if (order is None) == (invoice is None):
        raise ValueError("Een betaalintentie vereist precies één doel.")
    target = order if order is not None else invoice
    assert target is not None
    if target.tenant_id != tenant.pk:
        raise PaymentIntentConflict("Het betaaldoel hoort niet bij deze bakkerij.")
    key = str(idempotency_key).strip()
    if not key or len(key) > 64:
        raise ValueError("De provider-idempotentiesleutel moet 1 tot en met 64 tekens bevatten.")
    if amount <= 0:
        raise ValueError("Het betaalbedrag moet groter zijn dan nul.")

    with transaction.atomic():
        existing = _by_key(tenant, key)
        if existing is not None:
            return _adopt(existing, order, invoice, amount, method)
        try:
            with transaction.atomic():
                payment = Payment.objects.create(
                    intent_tenant_id=tenant.pk,
                    order=order,
                    invoice=invoice,
                    amount=amount,
                    method=method,
                    status="pending",
                    idempotency_key=key,
                    provider_creation_status=Payment.PROVIDER_CREATION_RESERVED,
                )
        except IntegrityError:
            existing = _by_key(tenant, key)
            if existing is not None:
                return _adopt(existing, order, invoice, amount, method)
            raise PaymentIntentConflict("Er loopt al een betaalintentie voor dit doel.") from None
    return PaymentIntentReservation(payment=payment, created=True)


def mark_payment_intent_submitted(payment: Payment) -> None:
    """Leg vast dat de provider de create-call aantoonbaar beantwoordde."""
    _mark_creation(payment, Payment.PROVIDER_CREATION_SUBMITTED)


def mark_payment_intent_ambiguous(payment: Payment) -> None:
    """Bewaar een timeout of transportbreuk als herneembare, levende poging."""
    payment.refresh_from_db(fields=["provider_creation_status"])
    if payment.provider_creation_status != Payment.PROVIDER_CREATION_SUBMITTED:
        _mark_creation(payment, Payment.PROVIDER_CREATION_AMBIGUOUS)


def mark_payment_intent_rejected(payment: Payment) -> None:
    """Open het doel pas na een bewezen definitieve providerafwijzing opnieuw."""
    Payment.objects.filter(pk=payment.pk).update(
        provider_creation_status=Payment.PROVIDER_CREATION_REJECTED,
        status="failed",
    )
    payment.provider_creation_status = Payment.PROVIDER_CREATION_REJECTED
    payment.status = "failed"


def _mark_creation(payment: Payment, status: str) -> None:
    if not payment.provider_creation_status:
        raise PaymentIntentConflict("Legacybetaling heeft geen providerintentieprotocol.")
    Payment.objects.filter(pk=payment.pk).update(provider_creation_status=status)
    payment.provider_creation_status = status


def _by_key(tenant: Tenant, key: str) -> Payment | None:
    return (
        Payment.objects.filter(
            intent_tenant_id=tenant.pk,
            idempotency_key=key,
        )
        .exclude(provider_creation_status="")
        .first()
    )


def _adopt(
    payment: Payment,
    order: Order | None,
    invoice: Invoice | None,
    amount: Decimal,
    method: str,
) -> PaymentIntentReservation:
    if (
        payment.order_id != (order.pk if order is not None else None)
        or payment.invoice_id != (invoice.pk if invoice is not None else None)
        or payment.amount != amount
        or payment.method != method
    ):
        raise PaymentIntentConflict("De provider-idempotentiesleutel hoort bij een andere poging.")
    if payment.status in TERMINAL_FAILURE_STATUSES:
        # Fail-closed vangnet (ADR-0002 regel 2), gedeeld door POS en incasso: een
        # mislukte poging wordt nooit stil als lopende poging teruggegeven.
        raise PaymentIntentAlreadyFailed("Deze poging is al mislukt.")
    return PaymentIntentReservation(payment=payment, created=False)
