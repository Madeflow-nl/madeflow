"""Kortingscode verzilveren binnen de ordertransactie: lock, hercontrole, verdelen, bevriezen.

Aangeroepen door ``populate_order_lines`` na de minimumcontrole: gratis-verzenddrempel en
minimumbedrag rekenen zo op het mandbedrag vóór korting, zoals de klant het zag. Het bedrag
bij het plaatsen is leidend (ook de koers bij sats). Sats zonder bitcoin telt niet mee en
blokkeert niets (geen korting, geen verzilvering). Fail-closed: sats met bitcoin maar zonder
koers weigert de hele order (``PromoError``, de transactie rolt terug).
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import IntegrityError, transaction

from core.services.activity_log import log_activity
from orders.models import Order
from payments.btcpay_rate import eur_rate
from pricing.vat import btc_eur_rate
from promotions.models import PromoCode, PromoRedemption
from promotions.services.discount import (
    PROMO_RATE_UNAVAILABLE,
    apply_discount_to_lines,
    discount_eur,
    discountable_subtotal_incl,
)
from promotions.services.quote import (
    PROMO_MAX_REACHED,
    PROMO_UNKNOWN,
    PROMO_USED,
    promo_already_used,
    promo_max_reached,
    resolve_promo,
)
from promotions.services.quote_discount import sats_need_bitcoin
from promotions.services.redemption import (
    PROMO_PICKUP_ONLY,
    PromoError,
    PromoRedemptionInput,
)

_ZERO = Decimal("0.00")


def _is_duplicate(exc: ValidationError) -> bool:
    """Komt de fout alleen van de constraint (geen veld)? Dat is de unique (code, e-mail)."""
    error_dict = getattr(exc, "error_dict", None)
    return error_dict is not None and set(error_dict) == {NON_FIELD_ERRORS}


def _locked_discount_promo(redemption: PromoRedemptionInput, order: Order) -> PromoCode:
    """De code opnieuw, onder rijlock; zelfde weigeringen als het cadeaupad."""
    tenant = order.tenant
    if order.tenant_id != redemption.tenant_id:
        raise PromoError(PROMO_UNKNOWN)
    promo = resolve_promo(tenant, redemption.code, lock=True)
    if promo is None or promo.pk != redemption.promo_id or not promo.is_discount:
        raise PromoError(PROMO_UNKNOWN)
    if promo_already_used(tenant, promo, redemption.email):
        raise PromoError(PROMO_USED)
    return promo


def redeem_discount_into_order(redemption: PromoRedemptionInput, order: Order) -> Decimal:
    """Verdeel de korting over de productregels en leg de verzilvering vast; geeft het bedrag.

    Onder de drempel, of een sats-code zonder bitcoin: geen korting en geen fout (de order gaat
    door, zoals bij een cadeau).
    De aanroeper telt daarna de totalen opnieuw. Twee gelijktijdige orders met hetzelfde
    e-mailadres: de tweede wacht op de rijlock en faalt; de unique (code, e-mail) is het
    DB-vangnet.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Verzilveren kan alleen binnen de ordertransactie.")
    promo = _locked_discount_promo(redemption, order)
    tenant = order.tenant
    subtotal = discountable_subtotal_incl(order.lines.select_related("product"))
    if subtotal < promo.min_amount_incl:
        return _ZERO
    if order.fulfilment_type == "delivery" and not promo.allows_post:
        raise PromoError(PROMO_PICKUP_ONLY)
    if promo_max_reached(tenant, promo):  # onder de rijlock: twee tegelijk tellen goed
        raise PromoError(PROMO_MAX_REACHED)
    rate: Decimal | None = None
    if promo.kind == PromoCode.KIND_SATS:
        if sats_need_bitcoin(promo, order.payment_method):
            return _ZERO
        rate = eur_rate(tenant)
        if rate is None:
            raise PromoError(PROMO_RATE_UNAVAILABLE)
        rate = btc_eur_rate(rate)  # vangnet: rekenen en bewaren met dezelfde 8 decimalen
    if tenant.gift_vouchers_enabled:
        # Een cadeaubon is geld: geen korting in dezelfde bestelling (kassa-cadeaubon.md).
        from vouchers.services.sale_guard import refuse_discount_on_voucher_order

        refuse_discount_on_voucher_order(order)
    applied = apply_discount_to_lines(order, discount_eur(promo, subtotal, rate))
    if applied <= 0:
        return _ZERO
    try:
        with transaction.atomic():
            redeemed = PromoRedemption.objects.create(
                tenant=tenant,
                promo=promo,
                order=order,
                email=redemption.email,
                discount_incl=applied,
                discount_sats=promo.discount_sats,
                btc_eur_rate=rate,
            )
    except IntegrityError:
        raise PromoError(PROMO_USED) from None
    except ValidationError as exc:
        # Alleen de unique (code, e-mail) is "al gebruikt"; een veldfout is een echte fout.
        if _is_duplicate(exc):
            raise PromoError(PROMO_USED) from None
        raise
    log_activity(
        tenant=tenant,
        actor=None,
        action="promo_redeemed",
        target_type="promo_code",
        target_id=promo.pk,
        target_label=f"actiecode {promo.code}",
        changes={
            "order_id": order.pk,
            "redemption_id": redeemed.pk,
            "kind": promo.kind,
            "discount_incl": str(applied),
            "discount_sats": promo.discount_sats,
            "btc_eur_rate": None if rate is None else str(rate),
        },
    )
    return applied
