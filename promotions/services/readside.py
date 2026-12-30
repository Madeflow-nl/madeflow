"""Actiekorting op documenten: factuur, bevestigingsmail en bevestigingspagina.

De korting zit al in de regeltotalen (docs/features/actiecodes.md, Korting); deze helper
geeft alleen wat er bij staat: code, bedrag incl. btw en bij sats het aantal sats. Geen
kortingslogica: lezers die regels optellen (factuursnapshot, dagomzet, credit, retour) kloppen
vanzelf. Een vrijgegeven verzilvering (geannuleerde order) toont niets meer.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Sum

from promotions.models import PromoRedemption

if TYPE_CHECKING:
    from orders.models import Order, OrderLine


@dataclass(frozen=True)
class PromoDiscountSummary:
    code: str
    amount_incl: Decimal
    sats: int | None


def promo_discount_summary(order: Order) -> PromoDiscountSummary | None:
    """Code, bedrag en sats van de actiekorting van deze order; ``None`` zonder (twee queries).

    Het bedrag komt uit de regels (``promo_discount``): vervalt een deel bij een
    backoffice-wijziging, dan toont de bevestiging niet meer dan er in de regels zit.
    """
    # audit: geen gebruikersactie - readonly weergave
    redemption = (
        PromoRedemption.objects.filter(
            tenant_id=order.tenant_id, order_id=order.pk, released_at__isnull=True
        )
        .select_related("promo")
        .first()
    )
    if redemption is None or not redemption.promo.is_discount:
        return None
    from orders.models import OrderLine

    amount = OrderLine.objects.filter(order_id=order.pk).aggregate(som=Sum("promo_discount"))["som"]
    if not amount or amount <= 0:
        return None
    return PromoDiscountSummary(
        code=redemption.promo.code,
        amount_incl=amount,
        sats=redemption.discount_sats,
    )


def invoice_promo_fields(summary: PromoDiscountSummary | None, line: OrderLine) -> dict[str, Any]:
    """Extra sleutels voor een factuurregel met kortingsdeel; leeg zonder korting.

    Alleen weergave: ``line_total``/``line_tax`` zijn al gekort, dus providers en btw-opbouw
    lezen deze sleutels niet.
    """
    if summary is None or not line.promo_discount or line.promo_discount <= 0:
        return {}
    return {"promo_code": summary.code, "promo_discount": str(line.promo_discount)}


def credit_promo_fields(
    item: dict[str, Any], credited: int, original_qty: int, already: int = 0
) -> dict[str, Any]:
    """Kortingsdeel van een creditregel: ``credited`` van ``original_qty`` stuks; leeg zonder.

    Alleen weergave, zoals ``invoice_promo_fields``: de creditbedragen komen al uit het gekorte
    regeltotaal. Maakt deze credit de regel compleet na ``already`` stuks, dan het restant,
    zodat de delen samen exact het kortingsdeel van de factuurregel zijn (koude blik 17 nov,
    2e ronde).
    """
    from pricing.vat import share_of

    code = item.get("promo_code")
    try:
        discount = Decimal(str(item.get("promo_discount") or "0"))
    except ArithmeticError:
        return {}
    if not code or discount <= 0 or credited <= 0 or original_qty <= 0:
        return {}
    if already > 0 and already + credited >= original_qty:
        share = discount - share_of(discount, already, original_qty)
    else:
        share = share_of(discount, credited, original_qty)
    return {"promo_code": code, "promo_discount": str(share)} if share > 0 else {}
