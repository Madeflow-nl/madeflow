"""Verzilveren: actiecode, gratis orderregel en order in één databasetransactie.

``prepare_promo_redemption`` controleert vooraf (zonder lock) en levert een kleine
servercontext; ``redeem_promo_into_order`` draait binnen de ordertransactie van
``create_order``, lockt de code, controleert opnieuw en schrijft de gratis regel
pas als de betaalde productregels de drempel halen. Een rollback verbruikt niets.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from core.models import Tenant
from core.services.activity_log import log_activity
from orders.models import Order, OrderLine
from orders.services.capacity_error import CapacityError
from orders.services.order_line_pricing import _price_product_line
from orders.services.order_line_writer import create_gift_order_line
from products.models import PriceCategory, Product
from promotions.models import PromoCode, PromoRedemption
from promotions.services.quote import (
    PROMO_MAX_REACHED,
    PROMO_SOLD_OUT,
    PROMO_UNKNOWN,
    PROMO_USED,
    promo_already_used,
    promo_max_reached,
    promo_reward_available,
    promo_subtotal_incl,
    resolve_promo,
)

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from orders.services.order_create import OrderLineInput

PROMO_NOT_WITH_GIFT = gettext_noop("Je kunt een actiecode niet samen met een cadeaucode gebruiken.")
PROMO_NOT_WITH_BOEKING = gettext_noop("Een actiecode kan niet bij een boeking.")
PROMO_PICKUP_ONLY = gettext_noop("Deze actie geldt alleen bij afhalen.")
PROMO_ONLY_NEEDS_PRODUCT = gettext_noop("Voeg minstens één product toe.")


class PromoError(ValueError):
    """Weigering met de klanttekst van state 5, 6 of 7; de hele order rolt terug."""

    def __init__(self, message: str) -> None:
        # NL-bron in, klanttekst in de taal van het request uit (COMMIT_49T020).
        self.message = gettext(message)
        super().__init__(self.message)


@dataclass(frozen=True)
class PromoRedemptionInput:
    """Servercontext voor ``create_order``; verzilveren lost de code opnieuw op."""

    tenant_id: int
    promo_id: int
    product_id: int | None  # leeg bij een kortingscode
    parent_id: int | None
    code: str
    email: str
    kind: str = PromoCode.KIND_PRODUCT
    quantity: int = 1  # stuks van het cadeau (``PromoCode.reward_quantity``)

    @property
    def is_discount(self) -> bool:
        return self.kind != PromoCode.KIND_PRODUCT


def prepare_promo_redemption(
    tenant: Tenant,
    code: str,
    email: str,
    *,
    payment_method: str | None = None,
    email_optional: bool = False,
) -> PromoRedemptionInput | None:
    """Vooraf controleren zonder te reserveren; lege code = geen actie.

    ``email_optional`` alleen voor de kassa-balie: zonder e-mailadres telt dan alleen het
    maximum van de code. De webshop vraagt altijd een adres; leeg zonder vlag is een fout.

    Een sats-korting geldt alleen bij bitcoin (besluit 2). Zonder bitcoin telt de code niet mee
    (``None``) en blokkeert hij de order nooit, onder en boven de drempel, net als de grijze
    regel in de checkout. Verzilveren toetst dat nog eens op de order zelf.
    """
    # audit: geen gebruikersactie - readonly voorcontrole, verzilveren logt zelf
    if not code.strip():
        return None
    if not email.strip() and not email_optional:
        raise ValueError("Een actiecode zonder e-mailadres kan alleen aan de kassa.")
    promo = resolve_promo(tenant, code)
    if promo is None:
        raise PromoError(PROMO_UNKNOWN)
    from promotions.services.quote_discount import sats_need_bitcoin

    if sats_need_bitcoin(promo, payment_method):
        return None
    if promo_max_reached(tenant, promo):
        raise PromoError(PROMO_MAX_REACHED)
    if not promo.is_discount and not promo_reward_available(tenant, promo):
        raise PromoError(PROMO_SOLD_OUT)
    normalized_email = email.strip().lower()
    if promo_already_used(tenant, promo, normalized_email):
        raise PromoError(PROMO_USED)
    if promo.is_discount:
        return PromoRedemptionInput(
            tenant.pk, promo.pk, None, None, promo.code, normalized_email, kind=promo.kind
        )
    product = promo.gift_product()
    return PromoRedemptionInput(
        tenant.pk,
        promo.pk,
        product.pk,
        product.parent_id,
        promo.code,
        normalized_email,
        quantity=promo.reward_quantity,
    )


def promo_for_order(
    redemption: PromoRedemptionInput,
    *,
    tenant: Tenant,
    lines: list[OrderLineInput],
    products: dict[int, Product],
    price_category: PriceCategory,
    account: CustomerAccount | None,
) -> PromoRedemptionInput | None:
    """Komt het cadeau er echt bij? Alleen als de mand de drempel haalt (koude blik C).

    Prijst de mandregels met dezelfde functie als de orderregelschrijver, zodat een mand
    onder de drempel nooit op beschikbaarheid, capaciteit of verzendsoort van het cadeau
    strandt. Een boeking gaat niet samen met een actiecode. Verzilveren toetst de drempel
    daarna nog eens op de geschreven regels.
    """
    # audit: geen gebruikersactie - onderdeel van create_order
    if any(product.boeking_effectief for product in products.values()):
        raise PromoError(PROMO_NOT_WITH_BOEKING)
    if redemption.is_discount:  # geen cadeauregel; de drempel toetst het verzilveren
        return redemption
    promo = PromoCode.objects.for_tenant(tenant).filter(pk=redemption.promo_id).first()
    if promo is None:
        raise PromoError(PROMO_UNKNOWN)
    subtotal = Decimal("0")
    for line in lines:
        if line.product_id is None:
            continue
        priced = _price_product_line(
            products[line.product_id],
            line.quantity,
            price_category,
            line.selected_option_ids,
            line.custom_text,
            account,
        )
        subtotal += priced.total_price + priced.total_tax
    return redemption if subtotal >= promo.min_amount_incl else None


def promo_capacity_line(redemption: PromoRedemptionInput) -> OrderLineInput:
    """Het cadeau telt mee voor beschikbaarheid, capaciteit, voorraad en verzendsoort."""
    from orders.services.order_create import OrderLineInput

    return OrderLineInput(product_id=redemption.product_id, quantity=redemption.quantity)


@contextmanager
def promo_capacity_guard(redemption: PromoRedemptionInput | None) -> Iterator[None]:
    """Een tekort op het cadeauproduct wordt state 7 in plaats van de generieke melding."""
    try:
        yield
    except CapacityError as exc:
        reward_ids = {redemption.product_id, redemption.parent_id} if redemption else set()
        if any(problem.product_id in reward_ids for problem in exc.problems):
            raise PromoError(PROMO_SOLD_OUT) from exc
        raise


def redeem_promo_into_order(
    redemption: PromoRedemptionInput, order: Order, price_category: PriceCategory
) -> OrderLine | None:
    """Lock, hercontrole, drempel en gratis regel; alleen binnen een transactie.

    Onder de drempel: geen regel en geen fout (de order gaat door zonder cadeau).
    Twee gelijktijdige orders met hetzelfde e-mailadres: de tweede wacht op de
    rijlock, ziet daarna de verzilvering en faalt; de unique (code, e-mail) is het
    DB-vangnet. Het maximum telt ook onder die lock, dus de laatste plek gaat naar
    precies één order. Bezorgen of post bij een code zonder "Ook per post" weigert.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Verzilveren kan alleen binnen de ordertransactie.")
    tenant = order.tenant
    if order.tenant_id != redemption.tenant_id:
        raise PromoError(PROMO_UNKNOWN)
    promo = resolve_promo(tenant, redemption.code, lock=True)
    if promo is None or promo.pk != redemption.promo_id:
        raise PromoError(PROMO_UNKNOWN)
    if promo_already_used(tenant, promo, redemption.email):
        raise PromoError(PROMO_USED)
    subtotal = promo_subtotal_incl(order.lines.select_related("product"))
    if subtotal < promo.min_amount_incl:
        if not order.lines.exists():
            # Alleen het cadeau, maar de drempel is intussen verhoogd: geen lege order.
            raise PromoError(PROMO_ONLY_NEEDS_PRODUCT)
        return None
    if order.fulfilment_type == "delivery" and not promo.allows_post:
        raise PromoError(PROMO_PICKUP_ONLY)
    if promo_max_reached(tenant, promo):  # onder de rijlock: twee tegelijk tellen goed
        raise PromoError(PROMO_MAX_REACHED)
    line = create_gift_order_line(
        order, promo.gift_product(), price_category, promo.reward_quantity
    )
    try:
        with transaction.atomic():
            redeemed = PromoRedemption.objects.create(
                tenant=tenant, promo=promo, order=order, order_line=line, email=redemption.email
            )
    except (IntegrityError, ValidationError):
        raise PromoError(PROMO_USED) from None
    log_activity(
        tenant=tenant,
        actor=None,
        action="promo_redeemed",
        target_type="promo_code",
        target_id=promo.pk,
        target_label=f"actiecode {promo.code}",
        changes={"order_id": order.pk, "order_line_id": line.pk, "redemption_id": redeemed.pk},
    )
    return line


def release_promo_for_cancelled_order(order: Order) -> PromoRedemption | None:
    """Geannuleerde order: de code is weer vrij voor dit e-mailadres (koude blik B).

    De verzilvering blijft staan als historie, met ``released_at``; "al gebruikt",
    de teller en de unieke regel tellen alleen niet-vrijgegeven verzilveringen.
    Idempotent: een tweede aanroep doet niets.
    """
    redeemed: PromoRedemption | None = (
        PromoRedemption.objects.for_tenant(order.tenant)
        .filter(order=order, released_at__isnull=True)
        .select_related("promo")
        .first()
    )
    if redeemed is None:
        return None
    redeemed.released_at = timezone.now()
    redeemed.save(update_fields=["released_at"])
    log_activity(
        tenant=order.tenant,
        actor=None,
        action="promo_released",
        target_type="promo_code",
        target_id=redeemed.promo_id,
        target_label=f"actiecode {redeemed.promo.code}",
        changes={"order_id": order.pk, "redemption_id": redeemed.pk},
    )
    return redeemed


def require_promo_without_gift(promo: PromoRedemptionInput | None, has_gift: bool) -> None:
    """Eerste versie: een actiecode en een cadeaucode gaan niet samen."""
    if promo is not None and has_gift:
        raise PromoError(PROMO_NOT_WITH_GIFT)
