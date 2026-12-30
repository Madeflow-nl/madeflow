"""Betaald per bank: facturen die in het boekhoudpakket zijn afgeletterd, op betaald (COMMIT_15).

Elke nacht per koppeling: de verstuurde, onbetaalde facturen die in dit pakket staan, en
daarvan wat het pakket aantoonbaar volledig betaald noemt. Die gaan op betaald, met bron het
pakket en een regel in het activiteitenlog. Er gaat geen ontvangst terug naar het pakket
(het geld staat daar al), dus ``accounting_payment_status`` blijft zoals hij was.

Niet hier: een factuur met een creditnota (volgt de creditlogica), een factuur die MadeFlow
al betaald noemt, en terugzetten naar onbetaald (dat doet nooit een machine).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from core.logging import get_logger
from core.services.activity_log import log_activity
from orders.models import AccountingConfig, Invoice

logger = get_logger(__name__)


@dataclass
class PaidSyncResult:
    checked: int = 0
    marked: list[str] = field(default_factory=list)


def candidates(config: AccountingConfig) -> QuerySet[Invoice]:
    """Verstuurde, onbetaalde facturen die in dit pakket staan en geen creditnota hebben."""
    return (
        Invoice.objects.filter(
            tenant=config.tenant,
            is_paid=False,
            is_credit_note=False,
            sent_at__isnull=False,
            accounting_sync_status="synced",
            accounting_provider=config.provider,
            credit_notes__isnull=True,
        )
        .exclude(accounting_external_id="")
        .order_by("pk")
    )


def _mark_paid(config: AccountingConfig, invoice_pk: int, provider_label: str) -> str:
    """Zet één factuur op betaald onder slot; '' als iemand anders hem al betaald zette."""
    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().get(tenant=config.tenant, pk=invoice_pk)
        if invoice.is_paid:
            return ""
        invoice.is_paid = True
        invoice.paid_at = timezone.now()
        invoice.save(update_fields=["is_paid", "paid_at", "updated_at"])
        log_activity(
            tenant=invoice.tenant,
            actor=None,
            action="invoice_paid_from_accounting",
            target_type="invoice",
            target_id=invoice.pk,
            target_label=invoice.invoice_number,
            changes={"bron": provider_label},
        )
    logger.info(
        "invoice_paid_from_accounting",
        extra={"invoice_number": invoice.invoice_number, "bron": provider_label},
    )
    return str(invoice.invoice_number)


def mark_paid_from_accounting(config: AccountingConfig, provider: Any) -> PaidSyncResult:
    """Zet afgeletterde facturen op betaald. Fouten van het pakket gaan door: dan wijzigt niets."""
    result = PaidSyncResult()
    if not provider.capabilities.open_invoices:
        return result
    invoices = list(candidates(config).values_list("pk", "accounting_external_id"))
    result.checked = len(invoices)
    if not invoices:
        return result
    paid = provider.paid_invoice_ids(config, [ext for _, ext in invoices])
    label = str(config.get_provider_display())
    for pk, external_id in invoices:
        if external_id.lower() in paid:
            number = _mark_paid(config, pk, label)
            if number:
                result.marked.append(number)
    return result
