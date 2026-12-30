"""Celery-tasks voor de orders-app.

Eerste task: ``process_moneybird_paid_webhook`` — zet een MadeFlow-factuur op
betaald nadat Moneybird ons via webhook seint dat de factuur daar op "betaald"
staat (bank-afletteren of Mollie-koppeling Moneybird-kant).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from core.logging import get_logger

if TYPE_CHECKING:
    from celery import Task

logger = get_logger(__name__)


@shared_task(  # type: ignore[untyped-decorator]
    bind=True,
    name="orders.tasks.process_moneybird_paid_webhook",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=5,
)
def process_moneybird_paid_webhook(self: Task, tenant_id: int, external_invoice_id: str) -> None:
    """Zet de MadeFlow-factuur op betaald op basis van een Moneybird paid-webhook.

    Idempotent: een al-betaalde factuur wordt niet opnieuw aangeraakt.
    Tenant-isolatie: factuur wordt alleen binnen ``tenant_id`` gezocht.
    Onbekende ``external_invoice_id`` -> log + no-op (geen exception, geen retry).
    """
    from orders.models import Invoice

    with transaction.atomic():
        invoice = (
            Invoice.objects.select_for_update()
            .filter(tenant_id=tenant_id, accounting_external_id=external_invoice_id)
            .first()
        )
        if invoice is None:
            logger.warning(
                "moneybird_paid_webhook_unknown_invoice",
                extra={"tenant_id": tenant_id, "external_invoice_id": external_invoice_id},
            )
            return

        if invoice.is_paid:
            return  # idempotent: al verwerkt door een eerdere push

        invoice.is_paid = True
        invoice.paid_at = timezone.now()
        fields = ["is_paid", "paid_at", "updated_at"]
        if invoice.is_credit_note and invoice.refunded_at is None:
            # Creditfactuur betaald in Moneybird = het geld is terug bij de klant
            # (besluit 5 okt). Status wordt dan "Terugbetaald".
            invoice.refunded_at = invoice.paid_at
            fields.append("refunded_at")
        invoice.save(update_fields=fields)

        logger.info(
            "moneybird_paid_webhook_processed",
            extra={"tenant_id": tenant_id, "invoice_number": invoice.invoice_number},
        )
