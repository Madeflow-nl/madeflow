"""Readonly quote van een kortingscode (euro, procent, sats bij bitcoin).

``build_promo_quote`` takt hierheen af zodra de code een korting is; onbekend, verlopen en
"maximum bereikt" zijn daar al afgehandeld. De cadeaustappen (voorraad, productprijs)
slaan we over: euro en procent kosten geen extra query. Sats vraagt alleen bij bitcoin de
koers (``payments.btcpay_rate.eur_rate``, gecachet); zonder koers is de korting er niet.
Verzilveren rekent bij het plaatsen opnieuw: dat bedrag is leidend.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils.translation import gettext, gettext_noop

from core.models import Tenant
from payments.btcpay_rate import eur_rate
from payments.services_btcpay import BITCOIN_METHOD
from pricing.utils import quantize_for_display
from promotions.models import PromoCode
from promotions.services.discount import PROMO_RATE_UNAVAILABLE, discount_eur
from promotions.services.quote import (
    STATUS_APPLIED,
    STATUS_BELOW_THRESHOLD,
    PromoQuote,
    _euro_taal,
)

STATUS_OTHER_METHOD = "andere_betaalmethode"
STATUS_RATE_UNKNOWN = "koers_onbekend"

PROMO_DISCOUNT_APPLIED = gettext_noop("%(code)s toegepast: %(bedrag)s korting")
PROMO_DISCOUNT_APPLIED_SATS = gettext_noop("%(code)s toegepast: %(bedrag)s korting (%(sats)s sats)")
PROMO_DISCOUNT_BELOW_THRESHOLD = gettext_noop(
    "Nog %(verschil)s tot je korting met %(code)s. Die geldt vanaf %(drempel)s."
)
PROMO_BITCOIN_ONLY = gettext_noop("Geldt bij betalen met bitcoin.")

_ZERO = Decimal("0.00")


def sats_need_bitcoin(promo: PromoCode, payment_method: str | None) -> bool:
    """Sats-korting zonder bitcoin als betaalmethode: de korting geldt dan niet (besluit 2)."""
    return promo.kind == PromoCode.KIND_SATS and payment_method != BITCOIN_METHOD


def _quote(
    promo: PromoCode,
    status: str,
    message: str,
    amount: Decimal = _ZERO,
    shortfall: Decimal = _ZERO,
) -> PromoQuote:
    return PromoQuote(
        status=status,
        message=message,
        code=promo.code,
        kind=promo.kind,
        discount_incl=amount,
        discount_sats=promo.discount_sats,
        applies=status == STATUS_APPLIED,
        threshold_incl=promo.min_amount_incl,
        shortfall_incl=quantize_for_display(shortfall),
        allows_post=promo.allows_post,
    )


def build_discount_quote(
    tenant: Tenant, promo: PromoCode, subtotal_incl: Decimal, payment_method: str | None
) -> PromoQuote:
    """Uitkomst van een kortingscode voor dit productbedrag en deze betaalmethode."""
    # audit: geen gebruikersactie - readonly berekening, verbruikt niets
    if not promo.is_discount:
        raise ValueError("Deze actiecode geeft geen korting.")
    shortfall = max(promo.min_amount_incl - subtotal_incl, _ZERO)
    if shortfall > 0:
        message = gettext(PROMO_DISCOUNT_BELOW_THRESHOLD) % {
            "verschil": _euro_taal(shortfall),
            "code": promo.code,
            "drempel": _euro_taal(promo.min_amount_incl),
        }
        return _quote(promo, STATUS_BELOW_THRESHOLD, message, shortfall=shortfall)
    if sats_need_bitcoin(promo, payment_method):
        return _quote(promo, STATUS_OTHER_METHOD, gettext(PROMO_BITCOIN_ONLY))
    rate = eur_rate(tenant) if promo.kind == PromoCode.KIND_SATS else None
    if promo.kind == PromoCode.KIND_SATS and rate is None:
        return _quote(promo, STATUS_RATE_UNKNOWN, gettext(PROMO_RATE_UNAVAILABLE))
    amount = discount_eur(promo, subtotal_incl, rate)
    values: dict[str, object] = {"code": promo.code, "bedrag": _euro_taal(amount)}
    if promo.kind == PromoCode.KIND_SATS:
        values["sats"] = promo.discount_sats
        message = gettext(PROMO_DISCOUNT_APPLIED_SATS) % values
    else:
        message = gettext(PROMO_DISCOUNT_APPLIED) % values
    return _quote(promo, STATUS_APPLIED, message, amount=amount)
