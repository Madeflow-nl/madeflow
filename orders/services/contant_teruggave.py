"""Contant teruggeven wat niet contant betaald was: de verschuiving in de boekhouding.

De klant pinde, betaalde met QR of in bitcoin, en krijgt contant terug. Dat geld staat op
de tussenrekening van die betaalwijze en komt uit de kas. De omzet is al weg (correctie of
nooit geboekt), dus wat overblijft is een verschuiving: een correctierij met totaal nul en
``payment_breakdown`` "pin +5, contant -5". Zo klopt de kas met de kastelling, die de
teruggave al meetelt, en houdt de tussenrekening het bedrag dat de aanbieder uitbetaalt.

De rij heeft geen ``correction_order``: de controles op bestellingen zouden hem anders
aan de omzet van die bestelling toerekenen.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import TYPE_CHECKING

from django.utils import timezone

from orders.models import DailyRevenue
from orders.services.daily_revenue import (
    KASGELD_GROEP,
    LA_SCHEIDING,
    boekgroep_van,
    payment_breakdown_rows,
)

if TYPE_CHECKING:
    from kassa.models_kaslade import Kaslade
    from orders.models import Order

_ZERO = Decimal("0.00")


def is_verschuiving(row: DailyRevenue) -> bool:
    """Is deze dagomzetrij alleen een verschuiving tussen betaalwijzen (geen omzet)?"""
    return bool(
        row.is_correction
        and row.total_incl_vat == 0
        and not row.category_breakdown
        and row.payment_breakdown
    )


def verschoven_bedrag(row: DailyRevenue) -> Decimal:
    """Het verschoven bedrag: de som van de positieve kant (de debet-som van het memoriaal)."""
    bedragen = [Decimal(str(p.get("amount") or "0")) for p in row.payment_breakdown or []]
    return sum((b for b in bedragen if b > 0), _ZERO)


def boek_contante_teruggave(
    order: Order, *, kaslade: Kaslade | None = None, bedrag: Decimal | None = None
) -> DailyRevenue | None:
    """Leg vast dat niet-contante betalingen van ``order`` contant teruggaan.

    Zonder ``bedrag`` alles; met ``bedrag`` zoveel, de oudste betaling eerst. Dat is dezelfde
    volgorde als de dagomzet: daar vangt de oudste betaling een lager totaal op.

    Aanroepen vóór de ``Refund``-records ontstaan: wat al teruggestort is telt niet mee.
    ``kaslade`` is de kassalade waar het geld uit komt (leeg of de standaardlade: de gewone
    kas). Geen niet-contante betaling: ``None``, er valt niets te verschuiven.
    """
    # audit: geen gebruikersactie - de aanroeper logt de retour of de teruggave zelf
    from orders.services.boekketen_rem import nieuwe_boekregels_aan

    if not nieuwe_boekregels_aan(order.tenant):
        return None
    per_groep: dict[str, Decimal] = defaultdict(Decimal)
    betaald = order.payments.filter(status="paid").order_by("created_at", "pk")
    for payment in betaald.prefetch_related("refunds"):
        al_terug = sum(
            (r.amount for r in payment.refunds.all() if r.status not in ("failed", "canceled")),
            _ZERO,
        )
        deel = max(payment.amount - al_terug, _ZERO)
        if bedrag is not None:
            deel = min(deel, bedrag)
            bedrag -= deel
        groep = boekgroep_van(payment)
        if deel > 0 and groep.split(LA_SCHEIDING, 1)[0] != KASGELD_GROEP:
            per_groep[groep] += deel
    if not per_groep:
        return None
    uit = KASGELD_GROEP
    if kaslade is not None and not kaslade.standaard:
        uit = f"{KASGELD_GROEP}{LA_SCHEIDING}{kaslade.pk}"
    per_groep[uit] = -sum(per_groep.values(), _ZERO)
    vandaag = timezone.localdate()
    rij: DailyRevenue = DailyRevenue.objects.create(
        tenant=order.tenant,
        date=vandaag,
        booking_date=vandaag,
        location=order.pickup_location,
        is_correction=True,
        order_count=0,
        category_breakdown=[],
        vat_breakdown=[],
        ledger_vat_breakdown=[],
        payment_breakdown=payment_breakdown_rows(per_groep),
    )
    return rij
