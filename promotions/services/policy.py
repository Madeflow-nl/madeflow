"""Wat een actiekorting na het plaatsen nog toelaat (docs/features/actiecodes.md, Korting).

Fail-closed: een order met sats-korting is goedkoper geworden onder de voorwaarde dat de klant
met bitcoin betaalt. Zolang die bitcoinbetaling er niet is, mag geen ander betaalpad (iDEAL bij
"opnieuw betalen", contant of pin aan de kassa) de order afrekenen; de korting wordt nooit
achteraf herberekend. Een vrijgegeven verzilvering (geannuleerde order) telt niet meer.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Exists, OuterRef, Sum

from core.constants import ORDER_STATUS_FAILED, ORDER_STATUS_PENDING
from core.services.activity_log import log_activity
from payments.models import Payment
from payments.services_btcpay import BITCOIN_METHOD
from pricing.vat import rescale_line_discount, vat_from_incl
from promotions.models import PromoRedemption

if TYPE_CHECKING:
    from orders.models import Order, OrderLine


#: Kassamelding en weigertekst bij een order met sats-korting (docs/features/actiecodes.md).
SATS_ORDER_BITCOIN_ONLY = (
    "Deze bestelling heeft een bitcoin-korting en kan alleen met bitcoin worden afgerekend."
)


#: Een order in deze statussen is nog niet voldaan. Elke stap daarbuiten loopt via de
#: activeringsguard (``OrderStatusService._guard_pending_to_processing``): betaald, of EUR 0.
_NOT_SETTLED = (ORDER_STATUS_PENDING, ORDER_STATUS_FAILED)


_ZERO_RATE = Decimal("0.00")


class SatsOrderBitcoinOnly(ValueError):
    """Een niet-bitcoin-betaalpad raakte een order die alleen met bitcoin betaald mag worden."""


def order_requires_bitcoin(order: Order) -> bool:
    """Heeft deze order een sats-korting die nog met bitcoin betaald moet worden?

    Eén query, tenant-gescoped, status vers uit de database. De regel geldt alleen zolang de
    order nog niet voldaan is (``pending``/``failed``) en er geen geslaagde bitcoinbetaling is.
    Een order die de activeringsguard passeerde (betaald, of een EUR 0-order via
    ``settle_zero_amount_order``) is voldaan: een restbedrag na een upsell aan de kassa mag dan
    gewoon contant, met pin of via QR. Is er geen korting meer over, dan geldt hij ook niet.
    """
    bitcoin_paid = Payment.objects.filter(
        order_id=OuterRef("order_id"), method=BITCOIN_METHOD, status="paid"
    )
    return (
        PromoRedemption.objects.filter(
            tenant_id=order.tenant_id,
            order_id=order.pk,
            order__status__in=_NOT_SETTLED,
            released_at__isnull=True,
            discount_sats__isnull=False,
            discount_incl__gt=0,
        )
        .exclude(Exists(bitcoin_paid))
        .exists()
    )


def refuse_non_bitcoin_payment(order: Order) -> None:
    """Centrale grendel voor elk niet-bitcoin-betaalpad (Mollie, terminal, betaallink, kassa).

    Fail-closed: vóór er een betaling of record ontstaat. De bitcoinpaden roepen dit niet aan.

    Raises:
        SatsOrderBitcoinOnly: de order heeft een sats-korting zonder bitcoinbetaling.
    """
    if order_requires_bitcoin(order):
        raise SatsOrderBitcoinOnly(SATS_ORDER_BITCOIN_ONLY)


def order_has_promo_discount(order: Order) -> bool:
    """Draagt deze order een korting in de productregels: actiecode of handmatig (kassa)?

    Een handmatige kassakorting (``orders.ManualDiscount``) staat net zo bevroren in de regels,
    dus dezelfde grendels gelden: niet door de klant te wijzigen of te splitsen.
    """
    from orders.models import ManualDiscount

    if ManualDiscount.objects.filter(tenant_id=order.tenant_id, order_id=order.pk).exists():
        return True
    return PromoRedemption.objects.filter(
        tenant_id=order.tenant_id,
        order_id=order.pk,
        released_at__isnull=True,
        discount_incl__gt=0,
    ).exists()


def keeps_frozen_discount(line: OrderLine, quantity: int, price_incl: Decimal) -> bool:
    """Blijft deze gekorte regel bij een backoffice-wijziging ongemoeid?

    De editor stuurt elke regel mee, met de catalogusprijs incl. btw. Een gekorte regel met
    hetzelfde aantal en dezelfde stukprijs houdt zijn bevroren bedragen (geen herverdeling).
    """
    return (
        line.promo_discount > 0
        and line.quantity == quantity
        and line.unit_price_incl_vat == price_incl
    )


def rescaled_line_discount(line: OrderLine, quantity: int, price_incl: Decimal) -> Decimal | None:
    """Nieuw kortingsdeel bij een ander aantal tegen dezelfde stukprijs; ``None`` = niet van toepassing.

    Besluit 12 (productowner, 17 nov "1a"): aan de balie of in de backoffice een stuk erbij of eraf
    houdt de korting per stuk, naar rato van het nieuwe aantal (``pricing.vat``). Een andere
    stukprijs is echt herprijzen: dan ``None`` en vervalt het deel (``drop_line_discount``).
    """
    if line.promo_discount <= 0 or line.unit_price_incl_vat != price_incl or quantity <= 0:
        return None
    return rescale_line_discount(
        line.promo_discount, line.quantity, quantity, price_incl * quantity
    )


def settle_line_discount(
    order: Order, line: OrderLine, quantity: int, price_incl: Decimal, actor_user: Any = None
) -> Decimal | None:
    """Wat een gewijzigde gekorte regel houdt: het herschaalde deel, of ``None`` (vervallen, gelogd)."""
    share = rescaled_line_discount(line, quantity, price_incl)
    if share is None:
        drop_line_discount(order, line, actor_user)
    return share


def freeze_rescaled_discount(line: OrderLine, share: Decimal | None) -> None:
    """Kort een regel waarvan de aanroeper net het ongekorte bedrag zette met ``share`` (incl.).

    Zelfde vorm als bij het plaatsen: btw uit het gekorte incl-bedrag, stukprijs blijft de
    catalogusprijs. ``None`` = geen korting, niets te doen. De aanroeper bewaart de regel en
    doet daarna ``sync_redemption_discount``.
    """
    if share is None:
        return
    rate = line.tax_rate or _ZERO_RATE
    net_incl = (line.total_price or _ZERO_RATE) + (line.total_tax or _ZERO_RATE) - share
    line.total_tax = vat_from_incl(net_incl, rate)
    line.total_price = net_incl - line.total_tax
    line.promo_discount = share


def drop_line_discount(order: Order, line: OrderLine, actor_user: Any = None) -> None:
    """Een gekorte regel wordt opnieuw geprijsd: zijn kortingsdeel vervalt zichtbaar.

    Zet alleen ``promo_discount`` op 0 (de aanroeper bewaart de regel) en legt het vervallen
    bedrag vast in het activiteitenlog. Geen herverdeling over andere regels (plan, besluit 8).
    """
    if line.promo_discount <= 0:
        return
    dropped = line.promo_discount
    line.promo_discount = Decimal("0.00")
    log_activity(
        tenant=order.tenant,
        actor=actor_user,
        action="promo_line_discount_dropped",
        target_type="order",
        target_id=order.pk,
        target_label=f"bestelling {order.order_number}",
        changes={"order_line_id": line.pk, "promo_discount": str(dropped)},
    )


def sync_redemption_discount(order: Order) -> None:
    """Na een backoffice-wijziging: ``discount_incl`` is de som van de resterende regelkortingen.

    Zo tonen bevestiging en mail niet meer korting dan er in de regels zit, en vervalt de
    bitcoinplicht als er niets meer over is (koude blik 17 nov). Een cadeau (0) blijft 0.
    """
    # audit: geen gebruikersactie - volgt de regelwijziging, die logt zelf (drop_line_discount)
    from orders.models import OrderLine

    remaining = OrderLine.objects.filter(order_id=order.pk).aggregate(som=Sum("promo_discount"))[
        "som"
    ] or Decimal("0.00")
    PromoRedemption.objects.filter(
        tenant_id=order.tenant_id, order_id=order.pk, released_at__isnull=True
    ).exclude(discount_incl=remaining).update(discount_incl=remaining)
