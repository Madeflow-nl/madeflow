"""Een open factuur aan de kassa betalen, contant of met pin (PLAN_KASSA_GEMENGD_BETALEN COMMIT_9).

Een klant op rekening die zijn factuur aan de balie betaalt: de betaling komt op de factuur
(``Payment.invoice``), contant in de kassalade van dit toestel, zodat de kastelling hem meetelt.
Is alles betaald, dan gaat de factuur op betaald en boekt de betaalsync de ontvangsten in het
pakket (kas of pin aan debiteur, ``invoice_receipts.kassa_candidates``). In delen kan: elke
betaling eigen bedrag, tot het restant.

Bij een SnelStart-koppeling kan het pas na de certificering (``boekketen_rem``).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Invoice
    from payments.models import Payment

METHODES = ("contant", "pin")
MAX_RESULTATEN = 8
NIET_TIJDENS_METING = gettext_noop(
    "Factuur betalen aan de kassa kan bij SnelStart pas vanaf 22 december."
)
NIET_AAN = gettext_noop("Factuur betalen aan de kassa staat voor deze bakkerij nog uit.")
_ZERO = Decimal("0.00")


class FactuurBetalenFout(ValueError):
    """Betalen kan niet; de tekst is voor de kassier."""


@dataclass(frozen=True)
class OpenFactuur:
    id: int
    nummer: str
    naam: str
    te_betalen: Decimal


def _open(tenant: Tenant) -> Any:
    from orders.models import Invoice

    return Invoice.objects.for_tenant(tenant).filter(
        is_credit_note=False, is_paid=False, via_dagomzet=False, total_incl_vat__gt=0
    )


def _naam(invoice: Invoice) -> str:
    snapshot = invoice.recipient_snapshot or {}
    return str(snapshot.get("company") or snapshot.get("person") or snapshot.get("email") or "")


def zoek_open_facturen(tenant: Tenant, zoekterm: str) -> list[OpenFactuur]:
    """Open facturen op nummer, bedrijf, naam of e-mail; nieuwste eerst."""
    from orders.services.factuur_saldo import factuur_saldo

    term = (zoekterm or "").strip()
    if len(term) < 2:
        return []
    facturen = _open(tenant).filter(
        Q(invoice_number__icontains=term)
        | Q(recipient_snapshot__company__icontains=term)
        | Q(recipient_snapshot__person__icontains=term)
        | Q(recipient_snapshot__email__icontains=term)
    )
    uitkomst = []
    for invoice in facturen.order_by("-invoice_date", "-pk")[:MAX_RESULTATEN]:
        saldo = factuur_saldo(invoice)
        if saldo.te_betalen > 0:
            uitkomst.append(
                OpenFactuur(invoice.pk, invoice.invoice_number, _naam(invoice), saldo.te_betalen)
            )
    return uitkomst


def betaal_factuur(
    *,
    tenant: Tenant,
    invoice_id: int,
    methode: str,
    bedrag: Decimal | None,
    idempotency_key: str,
    toestel: Any = None,
    actor: Any = None,
) -> Invoice:
    """Leg een betaling aan de kassa vast op een open factuur; geeft de bijgewerkte factuur."""
    from orders.models import Invoice
    from orders.services.boekketen_rem import factuur_betalen_aan, nieuwe_boekregels_aan

    if methode not in METHODES:
        raise FactuurBetalenFout(gettext("Kies contant of pin."))
    if not nieuwe_boekregels_aan(tenant):
        raise FactuurBetalenFout(gettext(NIET_TIJDENS_METING))
    if not factuur_betalen_aan(tenant):
        raise FactuurBetalenFout(gettext(NIET_AAN))
    with transaction.atomic():
        invoice: Invoice | None = _open(tenant).select_for_update().filter(pk=invoice_id).first()
        if invoice is None:
            bestaand: Invoice | None = (
                Invoice.objects.for_tenant(tenant).filter(pk=invoice_id).first()
            )
            if bestaand is not None and _al_geboekt(tenant, idempotency_key):
                return bestaand  # dubbel getikt: de eerste tik betaalde hem al
            raise FactuurBetalenFout(gettext("Deze factuur staat niet (meer) open."))
        payment = _al_geboekt(tenant, idempotency_key)
        if payment is None:
            payment = _betaling(tenant, invoice, methode, bedrag, idempotency_key, toestel)
            _log(tenant, actor, invoice, payment)
        _misschien_voldaan(invoice)
    return invoice


def _al_geboekt(tenant: Tenant, key: str) -> Payment | None:
    from payments.models import Payment

    return Payment.objects.filter(intent_tenant_id=tenant.pk, idempotency_key=key).first()


def _betaling(
    tenant: Tenant,
    invoice: Invoice,
    methode: str,
    bedrag: Decimal | None,
    key: str,
    toestel: Any,
) -> Payment:
    from orders.services.factuur_saldo import factuur_saldo
    from payments.models import Payment

    open_bedrag = factuur_saldo(invoice).te_betalen
    deel = open_bedrag if bedrag is None else bedrag
    if deel <= 0 or deel > open_bedrag:
        raise FactuurBetalenFout(gettext("Kies een bedrag tot het openstaande bedrag."))
    try:
        with transaction.atomic():
            payment = Payment.objects.create(
                invoice=invoice,
                method=methode,
                amount=deel,
                status="paid",
                paid_at=timezone.now(),
                intent_tenant_id=tenant.pk,
                idempotency_key=key,
                metadata={"bron": "kassa_factuur"},
            )
    except IntegrityError as exc:
        raise FactuurBetalenFout(gettext("Deze betaling is al vastgelegd.")) from exc
    if methode == "contant" and toestel is not None:
        from kassa.models_kaslade import BetalingKaslade, la_voor_toestel

        BetalingKaslade.objects.create(
            tenant_id=tenant.pk, payment=payment, kaslade=la_voor_toestel(toestel)
        )
    return payment


def _misschien_voldaan(invoice: Invoice) -> None:
    """Alles betaald: factuur op betaald en de ontvangsten naar het pakket (via de vlag)."""
    from orders.services.accounting_payment_sync import flag_payment_pending
    from orders.services.factuur_saldo import factuur_saldo

    if factuur_saldo(invoice).te_betalen > _ZERO:
        return
    invoice.is_paid = True
    invoice.paid_at = timezone.now()
    invoice.save(update_fields=["is_paid", "paid_at", "updated_at"])
    flag_payment_pending(invoice)


def _log(tenant: Tenant, actor: Any, invoice: Invoice, payment: Payment) -> None:
    log_activity(
        tenant=tenant,
        actor=actor,
        action="invoice_paid_at_counter",
        target_type="invoice",
        target_id=invoice.pk,
        target_label=invoice.invoice_number,
        changes={"methode": payment.method, "bedrag": str(payment.amount)},
    )
