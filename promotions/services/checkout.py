"""Actiecode in de webshop-checkout: meerveldregels (buitendeur én vangnet) en voorcontrole."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext, gettext_noop

from core.models import Tenant
from orders.services.webshop_checkout import CheckoutValidationError
from promotions.codes import PROMO_CODE_PATTERN, normalize_promo_code
from promotions.services.quote import (
    PROMO_MAX_REACHED,
    PROMO_UNKNOWN,
    promo_max_reached,
    resolve_promo,
)
from promotions.services.redemption import (
    PROMO_NOT_WITH_GIFT,
    PROMO_ONLY_NEEDS_PRODUCT,
    PROMO_PICKUP_ONLY,
    PromoError,
    PromoRedemptionInput,
    prepare_promo_redemption,
)

if TYPE_CHECKING:
    from orders.models import Order

PROMO_NO_RECURRING = gettext_noop("Een actiecode kan niet bij een vaste bestelling.")
PROMO_ONLY_NOT_FREE = gettext_noop(
    "Je bestelling is niet meer gratis. Ververs de pagina en probeer het opnieuw."
)


def is_promo_only(data: dict[str, Any]) -> bool:
    """Alleen het actiecode-cadeau: geen eigen regels, wel een code (de deeplink).

    Alleen bij afhalen of bezorgen: een recept per mail of toonbankverkoop zonder regels
    is nooit een cadeaubestelling (koude blik 15 okt, 4).
    """
    if data.get("fulfilment_type") not in ("pickup", "delivery"):
        return False
    return not data.get("lines") and bool(normalize_promo_code(data.get("promo_code") or ""))


def is_free_promo_only(data: dict[str, Any]) -> bool:
    """Alleen het cadeau en afhalen: € 0, dus geen betaalwijze en geen betaalstap."""
    return is_promo_only(data) and data.get("fulfilment_type") == "pickup"


def promo_rule_errors(tenant: Tenant, data: dict[str, Any]) -> dict[str, str]:
    """Regels die de code zelf nodig hebben; leeg = in orde (of geen code).

    Alleen het cadeau mag als de code bestaat en vanaf € 0 geldt; bezorgen of post
    alleen met "Ook per post"; maximum bereikt = op. Een sats-code zonder bitcoin telt niet mee
    en geeft hier dus geen fout. Een onbekende code bij gewone
    regels meldt het vangnet (``prepare_promo_redemption``), zoals voorheen.
    """
    if not normalize_promo_code(data.get("promo_code") or ""):
        return {}
    if not data.get("lines") and not is_promo_only(data):
        return {"lines": gettext(PROMO_ONLY_NEEDS_PRODUCT)}
    promo = resolve_promo(tenant, data.get("promo_code") or "")
    if promo is None:
        return {"promo_code": gettext(PROMO_UNKNOWN)} if is_promo_only(data) else {}
    if is_promo_only(data) and (promo.min_amount_incl > 0 or promo.is_discount):
        return {"lines": gettext(PROMO_ONLY_NEEDS_PRODUCT)}
    from promotions.services.quote_discount import sats_need_bitcoin

    if sats_need_bitcoin(promo, data.get("payment_method") or None):
        return {}  # telt niet mee zonder bitcoin, dus blokkeert hij ook niets (koude blik 17 nov)
    if data.get("fulfilment_type") == "delivery" and not promo.allows_post:
        return {"promo_code": gettext(PROMO_PICKUP_ONLY)}
    if promo_max_reached(tenant, promo):
        return {"promo_code": gettext(PROMO_MAX_REACHED)}
    return {}


def free_promo_only_data(data: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Gratis alleen-cadeau: een meegestuurde betaalwijze valt weg (geen Mollie)."""
    if not is_free_promo_only(data):
        return False, data
    return True, {**data, "payment_method": ""}


def settle_free_promo_only(order: Order, free: bool) -> None:
    """Binnen de ordertransactie: € 0 direct naar processing, anders terugrollen."""
    if not free:
        return
    from orders.services.order_creation_flow import settle_zero_amount_order

    if order.total > 0:
        raise CheckoutValidationError(gettext(PROMO_ONLY_NOT_FREE), 409)
    settle_zero_amount_order(order)


def promo_input_errors(code: str, *, has_gift: bool, recurring: bool) -> dict[str, str]:
    """Meerveldregel voor serializer en service: leeg = in orde (of geen code)."""
    normalized = normalize_promo_code(code)
    if not normalized:
        return {}
    if not PROMO_CODE_PATTERN.match(normalized):
        return {"promo_code": gettext(PROMO_UNKNOWN)}
    if recurring:
        return {"promo_code": gettext(PROMO_NO_RECURRING)}
    if has_gift:
        return {"promo_code": gettext(PROMO_NOT_WITH_GIFT)}
    return {}


def prepare_webshop_promo(
    tenant: Tenant, data: dict[str, Any], *, has_gift: bool
) -> PromoRedemptionInput | None:
    """Vangnet achter de serializer; verzilveren in ``create_order`` toetst opnieuw."""
    # audit: geen gebruikersactie - readonly voorcontrole, verzilveren logt zelf
    code = data.get("promo_code") or ""
    errors = promo_input_errors(
        code, has_gift=has_gift, recurring=data.get("recurring_intent") is not None
    )
    if errors:
        raise CheckoutValidationError(errors["promo_code"], 400)
    rule_errors = promo_rule_errors(tenant, data)
    if rule_errors:
        raise CheckoutValidationError(next(iter(rule_errors.values())), 400)
    try:
        return prepare_promo_redemption(
            tenant,
            code,
            data.get("customer_email") or "",
            payment_method=data.get("payment_method") or None,
        )
    except PromoError as exc:
        raise CheckoutValidationError(exc.message, 400) from None
