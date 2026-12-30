"""Storno van een incasso in Moneybird: een negatieve betaling op de factuur (30 nov 2026).

Mollie trekt een storno af van de volgende uitbetaling; op de bank staat geen aparte regel.
Zonder tegenboeking zegt Moneybird "betaald" terwijl MadeFlow herinnert, en blijft de
Tussenrekening Mollie het bedrag te hoog staan. Daarom registreert MadeFlow een negatieve
betaling met het kenmerk van de gestorneerde betaling, op grootboek Tussenrekening Mollie
(mapping 1300), net als de terugbetaling van een creditfactuur (keuze eigenaar 30 nov).

De storno wordt vastgelegd als ``InvoiceReceipt`` (soort storno, pakket moneybird): zo boekt
een tweede run niets dubbel, en kiest een volgende betaling een ander kenmerk dan het
gestorneerde.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.exceptions import AccountingSyncError
from core.services.activity_log import log_activity
from orders.models import AccountingSyncLog, InvoiceReceipt

if TYPE_CHECKING:
    from orders.models import Invoice

PROVIDER = "moneybird"


def charged_back_refs(invoice: Invoice) -> frozenset[str]:
    """Kenmerken van betalingen op deze factuur die in Moneybird al tegengeboekt zijn."""
    return frozenset(
        invoice.receipts.filter(provider=PROVIDER, kind=InvoiceReceipt.KIND_CHARGEBACK).values_list(
            "source_ref", flat=True
        )
    )


def _storno_row(invoice: Invoice, ref: str) -> InvoiceReceipt:
    """De storno-rij voor dit kenmerk; bestaat hij al, dan die (herkansing)."""
    # audit: geen gebruikersactie - volgt een storno die Mollie meldde (invoice_payment_confirm)
    try:
        with transaction.atomic():
            return InvoiceReceipt.objects.create(
                tenant_id=invoice.tenant_id,
                invoice=invoice,
                kind=InvoiceReceipt.KIND_CHARGEBACK,
                source_ref=ref,
                group=InvoiceReceipt.GROUP_MOLLIE,
                amount=-invoice.total_incl_vat,
                money_date=timezone.localdate(),
                provider=PROVIDER,
            )
    except IntegrityError:
        return InvoiceReceipt.objects.get(
            tenant_id=invoice.tenant_id, kind=InvoiceReceipt.KIND_CHARGEBACK, source_ref=ref
        )


def reverse_payment(config: Any, invoice: Invoice) -> None:
    """Boek de tegenhanger van de geregistreerde betaling van een weer geopende factuur.

    Alleen als er een betaling in Moneybird staat (``accounting_payment_external_id``) en de
    factuur na een storno weer open is. Geen kenmerk te vinden: fout (de bakker boekt zelf),
    nooit een gok. Fouten gaan naar de aanroeper, die de factuur op mislukt zet en meldt.
    """
    from orders.services.accounting_payment_sync import mollie_candidates
    from orders.services.providers.moneybird import push_payment

    if invoice.is_paid or invoice.is_credit_note:
        return
    if not (invoice.accounting_payment_external_id and invoice.accounting_external_id):
        # Er stond nog geen betaling in Moneybird: niets terug te draaien, niets te melden.
        if invoice.accounting_payment_status == "pending":
            invoice.accounting_payment_status = "skipped"
            invoice.save(update_fields=["accounting_payment_status", "updated_at"])
        return
    if invoice.accounting_payment_status == "synced":
        return  # de storno is al geboekt

    done = charged_back_refs(invoice)
    candidates = mollie_candidates(invoice, skip=done)
    pending = invoice.receipts.filter(
        provider=PROVIDER, kind=InvoiceReceipt.KIND_CHARGEBACK, booked_at__isnull=True
    ).first()
    if pending is not None:
        row = pending  # vorige poging mislukt: dezelfde storno opnieuw
    elif candidates:
        row = _storno_row(invoice, candidates[0].ref)
    else:
        raise AccountingSyncError(
            f"Storno op factuur {invoice.invoice_number}: de gestorneerde betaling is niet te "
            "vinden. Boek de tegenboeking zelf in Moneybird."
        )

    mapping = (config.credentials or {}).get("ledger_accounts_mapping") or {}
    external_id = push_payment(
        config,
        external_invoice_id=invoice.accounting_external_id,
        transaction_identifier=row.source_ref,
        price=f"{row.amount:.2f}",
        payment_date=row.money_date.isoformat(),
        ledger_account_id=str(mapping.get("1300") or ""),
    )
    row.mark_booked(external_id)
    log_activity(
        tenant=invoice.tenant,
        actor=None,
        action="invoice_chargeback_booked",
        target_type="Invoice",
        target_id=invoice.pk,
        target_label=invoice.invoice_number,
        changes={"pakket": PROVIDER, "kenmerk": row.source_ref, "bedrag": f"{row.amount:.2f}"},
    )
    invoice.mark_payment_synced(external_id)
    AccountingSyncLog.objects.create(invoice=invoice, status="synced", provider=PROVIDER)
