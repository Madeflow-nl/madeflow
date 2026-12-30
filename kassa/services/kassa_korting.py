"""Korting aan de kassa: handmatig (euro of procent) of een actiecode, één per order.

Eén service voor alle verkooppaden (PLAN_KASSA_ACTIECODES). De kassa stuurt alleen de soort
en het getal of de code, nooit een bedrag: de server rekent altijd zelf. Een handmatige
korting gebruikt dezelfde rekenweg als een actiekorting: alleen over productregels, nooit
meer dan het productbedrag, naar rato verdeeld en bevroren in ``OrderLine.promo_discount``.
Het ``ManualDiscount``-record legt vast wat er gegeven is en door wie.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.contrib.auth.models import User
from django.db import transaction
from django.utils.translation import gettext, gettext_noop

from core.services.activity_log import log_activity
from orders.models import ManualDiscount
from pricing.vat import percentage_of
from promotions.services.discount import apply_discount_to_lines, discountable_subtotal_incl
from promotions.services.redemption import (
    PromoError,
    PromoRedemptionInput,
    prepare_promo_redemption,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant
    from orders.models import Order

KORTING_EUR = "eur"
KORTING_PCT = "pct"
KORTING_CODE = "code"
SOORTEN = (KORTING_EUR, KORTING_PCT, KORTING_CODE)

KORTING_NIET_NUL = gettext_noop("Vul een korting groter dan nul in.")
KORTING_PCT_MAX = gettext_noop("Een korting is hooguit 100%.")
KORTING_AL_GEGEVEN = gettext_noop("Op deze bestelling staat al een korting.")
KORTING_CODE_OFFLINE = gettext_noop("Een actiecode kan alleen als de kassa online is.")
KORTING_CODE_LEEG = gettext_noop("Vul een actiecode in.")
KORTING_PIN_NUL = "Na de korting is het € 0,00. Reken af met contant."

_ZERO = Decimal("0.00")


class KortingError(ValueError):
    """Weigering met een tekst voor de kassamedewerker; de hele verkoop rolt terug."""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class KassaKorting:
    """Wat de kassa meestuurt: soort plus getal, of soort ``code`` plus de code."""

    soort: str
    waarde: Decimal | None = None
    code: str = ""
    email: str = ""

    @property
    def is_handmatig(self) -> bool:
        return self.soort in (KORTING_EUR, KORTING_PCT)


def check_handmatige_korting(korting: KassaKorting) -> None:
    """Fail-closed vangnet achter de serializer: soort en getal moeten kloppen."""
    # audit: geen gebruikersactie - validatie, het toepassen logt
    if korting.soort not in (KORTING_EUR, KORTING_PCT):
        raise ValueError(f"Geen handmatige korting: {korting.soort!r}")
    if korting.waarde is None or korting.waarde <= 0:
        raise KortingError(gettext(KORTING_NIET_NUL))
    if korting.soort == KORTING_PCT and korting.waarde > 100:
        raise KortingError(gettext(KORTING_PCT_MAX))


def handmatig_bedrag(korting: KassaKorting, subtotal_incl: Decimal) -> Decimal:
    """Het kortingsbedrag incl. btw; afgetopt op het productbedrag, nooit negatief."""
    # audit: geen gebruikersactie - berekening
    check_handmatige_korting(korting)
    assert korting.waarde is not None
    if korting.soort == KORTING_PCT:
        amount = percentage_of(subtotal_incl, korting.waarde)
    else:
        amount = korting.waarde
    return max(min(amount, subtotal_incl), _ZERO)


def order_heeft_korting(order: Order) -> bool:
    """Staat er al een korting op (actiecode of handmatig)? Dan geen tweede (één per order)."""
    if (
        hasattr(order, "promo_redemption")
        or ManualDiscount.objects.filter(tenant_id=order.tenant_id, order=order).exists()
    ):
        return True
    return order.lines.filter(promo_discount__gt=0).exists()


def apply_handmatige_korting(
    order: Order, korting: KassaKorting, *, user: AbstractBaseUser | AnonymousUser | None
) -> Decimal:
    """Verdeel de handmatige korting over de productregels; geeft het toegepaste bedrag.

    Alleen binnen de ordertransactie. Werkt de ordertotalen bij en legt ``ManualDiscount``
    plus een logregel vast. Een tweede korting op dezelfde order weigert.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Korting geven kan alleen binnen de ordertransactie.")
    check_handmatige_korting(korting)
    if order_heeft_korting(order):
        raise KortingError(gettext(KORTING_AL_GEGEVEN))
    if order.tenant.gift_vouchers_enabled:
        # Een cadeaubon is geld: geen korting in dezelfde bestelling (kassa-cadeaubon.md).
        from vouchers.services.sale_guard import refuse_discount_on_voucher_order

        refuse_discount_on_voucher_order(order)
    subtotal = discountable_subtotal_incl(order.lines.select_related("product"))
    applied = apply_discount_to_lines(order, handmatig_bedrag(korting, subtotal))
    if applied <= 0:
        return _ZERO
    order.recalculate_totals()
    assert korting.waarde is not None
    given_by = user if isinstance(user, User) else None
    ManualDiscount.objects.create(
        tenant=order.tenant,
        order=order,
        kind=korting.soort,
        value=korting.waarde,
        amount_incl=applied,
        given_by=given_by,
    )
    log_activity(
        tenant=order.tenant,
        actor=given_by,
        action="manual_discount",
        target_type="order",
        target_id=order.pk,
        target_label=f"order {order.pk}",
        changes={"kind": korting.soort, "value": str(korting.waarde), "amount_incl": str(applied)},
    )
    return applied


@dataclass(frozen=True)
class KortingVoorOrder:
    """Voorbereid op de order: een actiecode voor ``create_order`` of een handmatige korting."""

    promo: PromoRedemptionInput | None = None
    handmatig: KassaKorting | None = None


def prepare_kassa_korting(
    tenant: Tenant,
    korting: KassaKorting | None,
    *,
    payment_method: str | None,
    offline: bool = False,
) -> KortingVoorOrder:
    """Vooraf controleren, vóór de ordertransactie. Een code delegeert volledig naar promotions.

    Een code geldt aan de balie ook zonder e-mailadres (dan telt alleen het maximum). Offline
    kan een code niet: of hij nog geldig is weet alleen de server op het moment zelf. Een
    sats-code zonder bitcoin telt niet mee en blokkeert niets, net als in de webshop.
    """
    # audit: geen gebruikersactie - readonly voorcontrole, verzilveren en toepassen loggen zelf
    if korting is None:
        return KortingVoorOrder()
    if korting.is_handmatig:
        check_handmatige_korting(korting)
        return KortingVoorOrder(handmatig=korting)
    if korting.soort != KORTING_CODE:
        raise ValueError(f"Onbekende kortingssoort: {korting.soort!r}")
    if offline:
        raise KortingError(gettext(KORTING_CODE_OFFLINE))
    if not korting.code.strip():
        raise KortingError(gettext(KORTING_CODE_LEEG))
    try:
        promo = prepare_promo_redemption(
            tenant,
            korting.code,
            korting.email,
            payment_method=payment_method,
            email_optional=True,
        )
    except PromoError as exc:
        raise KortingError(exc.message) from None
    return KortingVoorOrder(promo=promo)


def apply_kassa_korting(
    order: Order,
    voorbereid: KortingVoorOrder,
    *,
    user: AbstractBaseUser | AnonymousUser | None,
) -> Decimal:
    """Na ``create_order`` en binnen dezelfde transactie: de handmatige korting toepassen.

    Een actiecode is dan al verzilverd door ``create_order(promo=...)``; hier gebeurt alleen
    de handmatige tak. Geeft het handmatig toegepaste bedrag (0 bij een code of geen korting).
    """
    if voorbereid.handmatig is None:
        return _ZERO
    return apply_handmatige_korting(order, voorbereid.handmatig, user=user)


def met_klantmail(korting: KassaKorting | None, customer: Any) -> KassaKorting | None:
    """Een code bij een bekende klant telt "één keer per e-mailadres" op diens adres."""
    if korting is None or korting.soort != KORTING_CODE or korting.email.strip():
        return korting
    if getattr(customer, "is_system", False) or not getattr(customer, "email", ""):
        return korting
    return replace(korting, email=customer.email)
