"""De bestellingen bij een factuur, ook voor credit- en aanvullende facturen.

Een gewone factuur hangt via ``Order.invoice`` aan zijn bestellingen. Een creditfactuur
(``credit_for``) en een aanvullende factuur (``aanvulling_op``) hebben geen eigen
bestellingen: ze horen bij die van hun origineel. Elke lezer die "de bestelling van deze
factuur" nodig heeft (PDF, mail, boeking, kassa) gaat via deze helper, zodat de drie
soorten niet elk een eigen route krijgen. Zie ``docs/features/aanvullende-factuur.md``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from orders.models import Invoice, Order
    from payments.models import Payment


def factuur_orders(invoice: Invoice) -> list[Order]:
    """Bestellingen van ``invoice``; voor een credit of aanvulling die van het origineel.

    Altijd binnen de tenant van de factuur: een verwijzing naar een factuur van een
    andere tenant levert nooit diens bestellingen op.
    """
    from orders.models import Order

    bron_id = invoice.pk
    if invoice.credit_for_id is not None:
        bron_id = invoice.credit_for_id
    elif invoice.aanvulling_op_id is not None:
        bron_id = invoice.aanvulling_op_id
    if bron_id is None:
        return []
    return list(
        Order.objects.filter(invoice_id=bron_id, tenant_id=invoice.tenant_id)
        .select_related("customer")
        .order_by("pk")
    )


def origineel(invoice: Invoice) -> Invoice:
    """De factuur waar de bestellingen aan hangen (zichzelf voor een gewone factuur)."""
    if invoice.credit_for_id is not None and invoice.credit_for is not None:
        return invoice.credit_for
    if invoice.aanvulling_op_id is not None and invoice.aanvulling_op is not None:
        return invoice.aanvulling_op
    return invoice


def betaling_hoort_bij(invoice: Invoice, payment: Payment) -> bool:
    """Hoort deze order-betaling bij de boeking van ``invoice``?

    Een aanvulling krijgt alleen de bijbetalingen die haar toegerekend zijn
    (``toegerekende_betalingen``); het origineel met aanvullingen laat de bijbetalingen van
    na zijn aanmaak aan die aanvullingen. Zonder aanvullingen verandert er niets.
    """
    if invoice.aanvulling_op_id is not None:
        return payment.pk in {p.pk for p in toegerekende_betalingen(invoice)}
    na_origineel = payment.paid_at is not None and payment.paid_at >= invoice.created_at
    if na_origineel and payment.purpose == "modification" and invoice.aanvullingen.exists():
        return False
    return True


def toegerekende_betalingen(invoice: Invoice) -> list[Payment]:
    """Bijbetalingen op de bestelling die bij deze aanvulling horen (koude blik 19 dec, MIDDEL 3).

    De aanvullingen van één origineel verdelen de bijbetalingen van na dat origineel op
    volgorde (oudste aanvulling eerst, oudste betaling eerst). Een betaling van precies het
    bedrag gaat voor, zodat twee bijbetalingen die vóór de sync binnenkwamen elk bij hun
    eigen aanvulling landen. Een aanvulling met eigen betalingen (betaallink, bitcoin) neemt
    niets uit de pot. Een gewone factuur of creditfactuur: leeg.
    """
    from payments.models import Payment

    bron = invoice.aanvulling_op
    if bron is None:
        return []
    orders = factuur_orders(invoice)
    # tenant-unscoped: gescoopt via de tenant-gebonden orders van het origineel
    pot = list(
        Payment.objects.filter(
            order__in=orders,
            status="paid",
            purpose=Payment.PURPOSE_MODIFICATION,
            paid_at__gte=bron.created_at,
        ).order_by("paid_at", "pk")
    )
    for aanvulling in bron.aanvullingen.order_by("pk"):
        if aanvulling.payments.filter(status="paid").exists():
            gekregen: list[Payment] = []
        else:
            gekregen = _neem_uit_pot(pot, aanvulling.total_incl_vat)
        if aanvulling.pk == invoice.pk:
            return gekregen
    return []


def _neem_uit_pot(pot: list[Payment], bedrag: Decimal) -> list[Payment]:
    """Haal betalingen voor ``bedrag`` uit ``pot`` (muteert de pot)."""
    for p in pot:
        if p.amount == bedrag:
            pot.remove(p)
            return [p]
    gekregen: list[Payment] = []
    som = Decimal("0")
    while pot and som < bedrag:
        p = pot.pop(0)
        gekregen.append(p)
        som += p.amount
    return gekregen
