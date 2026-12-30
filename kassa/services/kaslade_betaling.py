"""In welke la ging een contante betaling (PLAN_KASLADES COMMIT_2).

Aan de kassa is het toestel bekend: dan wordt de la van dat toestel vastgelegd op de betaling
(``leg_la_vast``). Is er niets vastgelegd (oude betalingen, de backoffice, afhalen zonder toestel),
dan volgt de la uit de afhaallocatie van de bestelling, en anders is het de standaardla.
"""

from __future__ import annotations

from typing import Any

from kassa.models_kaslade import (
    BetalingKaslade,
    Kaslade,
    la_voor_locatie,
    la_voor_toestel,
)

CONTANT = "contant"


def leg_la_vast(order: Any, toestel: Any) -> int:
    """Leg voor de contante, betaalde betalingen van deze bestelling de la van het toestel vast.

    Zonder toestel gebeurt er niets: dan bepaalt ``la_van_betaling`` de la later. Een betaling die
    al een la heeft, houdt die. Geeft het aantal nieuw vastgelegde betalingen.
    """
    # audit: geen gebruikersactie - kenmerk van de verkoop zelf, de verkoop wordt al gelogd
    if toestel is None:
        return 0
    la = la_voor_toestel(toestel)
    nieuw = 0
    for payment in order.payments.filter(status="paid", method=CONTANT):
        _, gemaakt = BetalingKaslade.objects.get_or_create(
            payment=payment, tenant_id=order.tenant_id, defaults={"kaslade": la}
        )
        nieuw += int(gemaakt)
    return nieuw


def la_van_betaling(payment: Any) -> Kaslade:
    """De la van deze contante betaling: vastgelegd, anders die van de locatie, anders standaard."""
    order = getattr(payment, "order", None)
    tenant = order.tenant if order is not None else payment.invoice.tenant
    vast = (
        BetalingKaslade.objects.filter(payment=payment, tenant=tenant)
        .select_related("kaslade")
        .first()
    )
    if vast is not None:
        return vast.kaslade
    location = getattr(order, "pickup_location", None) if order is not None else None
    return la_voor_locatie(tenant, location)


def _eigen(la: Kaslade, pad: str) -> Any:
    """Voorwaarde: deze betaling hoort bij de niet-standaard la ``la`` (``pad`` = weg naar Payment)."""
    from django.db.models import Q

    vast = Q(**{f"{pad}kaslade_keuze__kaslade": la})
    via_locatie = Q(**{f"{pad}kaslade_keuze__isnull": True}) & Q(
        **{
            f"{pad}order__pickup_location__kaslade_keuze__kaslade": la,
            f"{pad}order__pickup_location__kaslade_keuze__kaslade__actief": True,
        }
    )
    return vast | via_locatie


def in_la(qs: Any, la: Kaslade, pad: str = "") -> Any:
    """Beperk betalingen (of teruggaven via ``pad="payment__"``) tot de la, in één query.

    Een niet-standaard la: wat er vastgelegd is, of zonder vastlegging via de afhaallocatie.
    De standaardla: alles wat niet bij een andere actieve la hoort (keuze 3a: oude betalingen en
    alles zonder keuze vallen hier).
    """
    if not la.standaard:
        return qs.filter(_eigen(la, pad))
    andere = Kaslade.objects.filter(tenant_id=la.tenant_id, actief=True, standaard=False)
    for other in andere:
        qs = qs.exclude(_eigen(other, pad))
    return qs
