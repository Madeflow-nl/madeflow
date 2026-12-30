"""Ontvangsten op facturen vastleggen, één rij per geldgebeurtenis (COMMIT_12a).

Wat hier staat is wat MadeFlow zeker weet over geld op een factuur:

- **betaling**: de factuur staat op betaald en het kenmerk bij de betaalaanbieder is bekend
  (bitcoin eerst, anders Mollie: betaallink, betaalde bestelling of incasso);
- **storno**: een incasso is teruggeboekt; elke nog niet gestorneerde betaling krijgt een
  tegenrij met hetzelfde kenmerk en het bedrag met omgekeerd teken (keuze eigenaar 30 nov, 1a);
- **terugbetaling**: een creditnota is via Mollie terugbetaald, één rij per terugbetaling.

Vastleggen is idempotent: het kenmerk is uniek per soort, dus een tweede webhook of een
tweede nachtrun legt niets dubbel vast. Hier wordt niets naar een pakket gestuurd.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.exceptions import AccountingSyncError
from orders.models import InvoiceReceipt
from orders.services.accounting_payment_sync import (
    PaidCandidate,
    bitcoin_candidates,
    mollie_candidates,
)

if TYPE_CHECKING:
    from datetime import date

    from orders.models import Invoice


class ReceiptUnclear(AccountingSyncError):
    """De factuur staat op betaald, maar de betaling is niet eenduidig vast te stellen."""


def _record(
    invoice: Invoice,
    *,
    kind: str,
    source_ref: str,
    group: str,
    amount: Decimal,
    money_date: date,
    provider: str,
) -> InvoiceReceipt | None:
    """Leg één gebeurtenis vast; bestaat hij al (zelfde soort en kenmerk), dan niets."""
    # audit: geen gebruikersactie - volgt een betaling, storno of terugbetaling die MadeFlow al vastlegde
    try:
        with transaction.atomic():
            return InvoiceReceipt.objects.create(
                tenant_id=invoice.tenant_id,
                invoice=invoice,
                kind=kind,
                source_ref=source_ref,
                group=group,
                amount=amount,
                money_date=money_date,
                provider=provider,
            )
    except IntegrityError:
        return None


def open_payments(invoice: Invoice) -> list[InvoiceReceipt]:
    """Betalingen op deze factuur waar nog geen storno tegenover staat."""
    rows = list(invoice.receipts.all())
    charged_back = {r.source_ref for r in rows if r.kind == InvoiceReceipt.KIND_CHARGEBACK}
    return [
        r
        for r in rows
        if r.kind == InvoiceReceipt.KIND_PAYMENT and r.source_ref not in charged_back
    ]


def _refunds(credit_note: Invoice, provider: str) -> list[InvoiceReceipt]:
    from payments.models import Refund

    if credit_note.refunded_at is None:
        return []
    created = []
    refunds = credit_note.credit_refunds.filter(
        status=Refund.STATUS_REFUNDED, mollie_refund_id__isnull=False
    ).order_by("id")
    for refund in refunds:
        row = _record(
            credit_note,
            kind=InvoiceReceipt.KIND_REFUND,
            source_ref=str(refund.mollie_refund_id),
            group=InvoiceReceipt.GROUP_MOLLIE,
            amount=-refund.amount,
            money_date=timezone.localtime(credit_note.refunded_at).date(),
            provider=provider,
        )
        if row is not None:
            created.append(row)
    return created


def record_receipts(invoice: Invoice, provider: str) -> list[InvoiceReceipt]:
    """Leg vast wat er sinds de vorige keer op deze factuur aan geld binnenkwam.

    Geeft de nieuwe rijen. De betaling is de eerste betaalde betaling die nog niet gestorneerd
    is (bitcoin, dan Mollie: bestelling, incasso, betaallink), met het werkelijk betaalde
    bedrag; is dat onbekend, dan het factuurtotaal. Geen kenmerk te vinden: niets (de factuur
    wacht, net als bij Moneybird). Staat de factuur op betaald terwijl elke gevonden betaling
    al gestorneerd is, dan is niet vast te stellen welke het nu is: ``ReceiptUnclear``.
    """
    if invoice.is_credit_note:
        return _refunds(invoice, provider)
    if not invoice.is_paid:
        return []
    kassa = kassa_candidates(invoice)
    if kassa:
        return record_kassa_receipts(invoice, provider, kassa)
    if open_payments(invoice):
        return []

    charged_back = frozenset(
        invoice.receipts.filter(kind=InvoiceReceipt.KIND_CHARGEBACK).values_list(
            "source_ref", flat=True
        )
    )
    every = bitcoin_candidates(invoice)
    candidates = [c for c in every if c.ref not in charged_back]
    if not candidates:
        candidates = mollie_candidates(invoice, skip=charged_back)
    if not candidates:
        if every or charged_back:
            raise ReceiptUnclear(
                f"Factuur {invoice.invoice_number} staat op betaald, maar elke gevonden "
                "betaling is al gestorneerd. Boek deze ontvangst zelf."
            )
        return []

    if invoice.aanvulling_op_id is not None and len(candidates) > 1:
        # Aanvulling gedekt door meer bijbetalingen (KRS-2026-3007: drie): elk apart.
        return _record_elk(invoice, candidates, provider)
    paid = candidates[0]
    paid_at = paid.paid_at or invoice.paid_at or timezone.now()
    row = _record(
        invoice,
        kind=InvoiceReceipt.KIND_PAYMENT,
        source_ref=paid.ref,
        group=paid.group,
        amount=paid.amount if paid.amount is not None else invoice.total_incl_vat,
        money_date=timezone.localtime(paid_at).date(),
        provider=provider,
    )
    return [row] if row is not None else []


def _record_elk(
    invoice: Invoice, candidates: list[PaidCandidate], provider: str
) -> list[InvoiceReceipt]:
    """Elke kandidaat als eigen ontvangst met zijn eigen bedrag (een bestaande blijft staan)."""
    rijen = []
    for paid in candidates:
        row = _record(
            invoice,
            kind=InvoiceReceipt.KIND_PAYMENT,
            source_ref=paid.ref,
            group=paid.group,
            amount=paid.amount if paid.amount is not None else invoice.total_incl_vat,
            money_date=timezone.localtime(paid.paid_at or timezone.now()).date(),
            provider=provider,
        )
        if row is not None:
            rijen.append(row)
    return rijen


def kassa_candidates(invoice: Invoice) -> list[PaidCandidate]:
    """Betalingen aan de kassa op deze factuur (contant of pin), elk met een eigen kenmerk.

    Contant uit een andere kassalade krijgt de la erbij (``contant@<la>``), net als de dagomzet,
    zodat het pakket het op de kas van die la zet.
    """
    from orders.services.daily_revenue import boekgroep_van

    return [
        PaidCandidate(f"kassa-{p.pk}", boekgroep_van(p), p.amount, p.paid_at)
        for p in invoice.payments.filter(
            status="paid", method__in=("contant", "pin"), metadata__bron="kassa_factuur"
        ).order_by("paid_at", "pk")
    ]


def record_kassa_receipts(
    invoice: Invoice, provider: str, kassa: list[PaidCandidate] | None = None
) -> list[InvoiceReceipt]:
    """Leg elke kassabetaling op deze factuur vast als ontvangst; een bestaande blijft staan."""
    created = []
    for paid in kassa if kassa is not None else kassa_candidates(invoice):
        row = _record(
            invoice,
            kind=InvoiceReceipt.KIND_PAYMENT,
            source_ref=paid.ref,
            group=paid.group,
            amount=paid.amount if paid.amount is not None else invoice.total_incl_vat,
            money_date=timezone.localtime(paid.paid_at or timezone.now()).date(),
            provider=provider,
        )
        if row is not None:
            created.append(row)
    return created


def record_chargeback(invoice: Invoice) -> list[InvoiceReceipt]:
    """Zet tegenover elke nog niet gestorneerde betaling een storno (omgekeerd teken).

    Was de betaling nog niet vastgelegd, dan is er niets terug te draaien en ook niets
    geboekt: geen rij.
    """
    created = []
    for payment in open_payments(invoice):
        row = _record(
            invoice,
            kind=InvoiceReceipt.KIND_CHARGEBACK,
            source_ref=payment.source_ref,
            group=payment.group,
            amount=-payment.amount,
            money_date=timezone.localdate(),
            provider=payment.provider,
        )
        if row is not None:
            created.append(row)
    return created
