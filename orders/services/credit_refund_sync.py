"""Status van credit-refunds bijwerken: factuur-webhook, dagelijks vangnet, verversen.

Zelfde pad overal: per betaling ``RefundService.sync_from_mollie``, daarna een
wachtende refund starten, en refunds met een verloren Mollie-antwoord nagevragen.
Zie ``docs/features/creditfactuur-terugstorten.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import Q

from core.logging import get_logger
from orders.models import Invoice
from orders.services.credit_refund_service import _lost_refunds, start_next_waiting_credit_refund
from payments.models import Payment, Refund

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)


def sync_credit_refunds_for_webhook(mollie_id: str, *, tenant: Tenant | None = None) -> bool:
    """Factuur-webhook over een betaallink-betaling met credit-refunds: sync die refunds.

    Contract: ``True`` als ``mollie_id`` een factuurbetaling zonder incasso-mandaat
    is waar een creditfactuur op terugstort (dan is de webhook hiermee afgehandeld
    en hoort hij niet bij de incasso-afhandeling); anders ``False``. Een Mollie-fout
    wordt gelogd, nooit doorgegeven: de webhook antwoordt altijd 200.
    """
    if not mollie_id.startswith("tr_"):
        return False  # refund-overgangen komen op het betaling-id, nooit op een pl_-link
    payments = Payment.objects.filter(
        mollie_payment_id=mollie_id,
        invoice__isnull=False,
        direct_debit_mandate__isnull=True,
        refunds__credit_note__isnull=False,
    ).select_related("invoice__tenant")
    if tenant is not None:
        payments = payments.filter(invoice__tenant=tenant)
    payment = payments.distinct().first()
    if payment is None or payment.invoice is None:
        return False
    _sync_payment_refunds(payment, payment.invoice.tenant)
    return True


def reverify_open_credit_refunds(tenant: Tenant) -> int:
    """Dagelijks vangnet: open credit-refunds van deze tenant opnieuw bij Mollie navragen.

    Contract: per betaling met een lopende credit-refund één sync (zelfde pad als de
    webhook); een wachtende refund zonder lopende voorganger wordt alsnog gestart.
    Geeft het aantal nagevraagde betalingen terug; een fout stopt de ronde niet.
    """
    open_refunds = Refund.objects.filter(credit_note__tenant=tenant).exclude(
        status__in=Refund.TERMINAL_STATUSES
    )
    payment_ids = set(open_refunds.values_list("payment_id", flat=True))
    # Ook een wachtende order-refund (annulering achter een credit-refund) mag nooit
    # blijven staan als er niets meer loopt.
    waiting = Refund.objects.filter(
        Q(payment__order__tenant=tenant) | Q(payment__invoice__tenant=tenant),
        status=Refund.STATUS_QUEUED,
        metadata__waiting_for_active_refund=True,
    )
    payment_ids |= set(waiting.values_list("payment_id", flat=True))
    for payment in Payment.objects.filter(pk__in=payment_ids):
        _sync_payment_refunds(payment, tenant)
        # audit: geen gebruikersactie - dagelijkse controle van open terugstortingen
        start_next_waiting_credit_refund(payment, tenant=tenant)
    for credit_note in Invoice.objects.filter(
        tenant=tenant,
        is_credit_note=True,
        refunded_at__isnull=True,
        credit_refunds__mollie_refund_id__isnull=True,
    ).distinct():
        _adopt_lost(credit_note)
    return len(payment_ids)


def _adopt_lost(credit_note: Invoice) -> None:
    """Vraag credit-refunds met een verloren Mollie-antwoord na; fouten alleen loggen."""
    from payments.refund_service import RefundService

    tenant = credit_note.tenant
    lost = _lost_refunds(credit_note)
    if not lost or tenant.is_demo or not tenant.mollie_api_key:
        return
    try:
        service = RefundService(tenant=tenant)
        for refund in lost:
            service.adopt_lost_credit_refund(refund)
    except Exception:
        logger.exception("credit_refund_adopt_lost_failed", credit_note_id=credit_note.pk)


def _sync_payment_refunds(payment: Payment, tenant: Tenant) -> None:
    from payments.refund_service import RefundService

    if tenant.is_demo or not tenant.mollie_api_key:
        return
    try:
        RefundService(tenant=tenant).sync_from_mollie(payment)
    except Exception:
        logger.exception("credit_refund_sync_failed", payment_id=payment.pk)


def refresh_credit_refund(credit_note: Invoice) -> None:
    """Knop "Status verversen": de refunds van deze creditfactuur nu bij Mollie navragen.

    Contract: zelfde pad als webhook en vangnet; raakt alleen betalingen waarop
    deze creditfactuur een open refund heeft. Fouten worden gelogd.
    """
    payment_ids = set(
        Refund.objects.filter(credit_note=credit_note)
        .exclude(status__in=Refund.TERMINAL_STATUSES)
        .values_list("payment_id", flat=True)
    )
    for payment in Payment.objects.filter(pk__in=payment_ids):
        _sync_payment_refunds(payment, credit_note.tenant)
        # audit: geen gebruikersactie - alleen status ophalen, geen wijziging door de bakker
        start_next_waiting_credit_refund(payment, tenant=credit_note.tenant)
    _adopt_lost(credit_note)


def failed_credit_refunds(tenant: Tenant) -> list[dict[str, str]]:
    """Creditfacturen waarvan de Mollie-terugstorting mislukt is, voor de dagronde.

    Contract: alleen status ``refund_failed`` van deze tenant, nieuwste eerst; per
    stuk nummer, klant, bedrag en de melding van Mollie. Leest alleen.
    """
    candidates = (
        Invoice.objects.filter(
            tenant=tenant,
            is_credit_note=True,
            refunded_at__isnull=True,
            credit_refunds__status__in=[Refund.STATUS_FAILED, Refund.STATUS_CANCELED],
        )
        .distinct()
        .prefetch_related("credit_refunds")
        .order_by("-created_at")
    )
    rows = []
    for credit in candidates:
        if credit.status != "refund_failed":
            continue
        latest = max(credit.credit_refunds.all(), key=lambda r: (r.created_at, r.pk))
        snapshot = credit.recipient_snapshot or {}
        rows.append(
            {
                "invoice_number": credit.invoice_number,
                "customer_name": snapshot.get("company") or snapshot.get("person") or "",
                "amount": f"{abs(credit.total_incl_vat):.2f}".replace(".", ","),
                "reason": str(latest.metadata.get("mollie_error", "")),
            }
        )
    return rows
