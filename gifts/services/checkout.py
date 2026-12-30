"""Cadeau in de gewone webshopcheckout: prijs eerst, betaalcontrole alleen bij saldo.

Houdt de cadeaulogica uit ``orders/services/webshop_checkout.py``. De checkout
roept ``prepare_webshop_gift`` aan vóór klant- of orderaanmaak en ``settle``
binnen dezelfde transactie als ``create_order``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext, gettext_noop

from core.models import Tenant
from gifts.models import GiftGrant
from gifts.services.credentials import InvalidGiftCredential, _digest, load_gift_token
from gifts.services.quote import (
    GIFT_NO_RECURRING,
    GiftCredential,
    GiftQuoteError,
    build_gift_quote,
    gift_input_errors,
)
from gifts.services.redemption import GiftRedemption
from orders.models import Order
from orders.services.checkout_payment_validation import validate_checkout_payment
from orders.services.order_create import OrderLineInput
from orders.services.order_creation_flow import settle_zero_amount_order
from orders.services.webshop_checkout import (
    CheckoutResolution,
    CheckoutValidationError,
    resolve_checkout_price_context,
)

if TYPE_CHECKING:
    from accounts.models import CustomerAccount

GIFT_CHOOSE_PAYMENT = gettext_noop("Kies hoe je het resterende bedrag wilt betalen.")
GIFT_PRICE_CHANGED = gettext_noop(
    "De prijs is net gewijzigd. Controleer je bestelling en probeer het opnieuw."
)
GIFT_REPLAY_MISMATCH = gettext_noop(
    "Deze bestelling is al geplaatst. Vernieuw de pagina en probeer het opnieuw."
)


def gift_credential_from(data: dict[str, Any]) -> GiftCredential:
    """Alleen code of mailtoken komt van de client; de rest bepaalt de server."""
    return GiftCredential(
        code=(data.get("gift_code") or "").strip(), token=(data.get("gift_token") or "").strip()
    )


def order_line_inputs(data: dict[str, Any]) -> list[OrderLineInput]:
    """Gewone mandregels uit gevalideerde checkout- of quote-input."""
    return [
        OrderLineInput(
            product_id=line["product_id"],
            quantity=line["quantity"],
            selected_option_ids=line.get("selected_option_ids", []),
            custom_text=line.get("custom_text"),
        )
        for line in data.get("lines", [])
    ]


@dataclass(frozen=True)
class WebshopGift:
    """Vooraf getoetst cadeau; ``settle`` bewaakt de EUR 0-tak binnen de transactie."""

    resolution: CheckoutResolution
    redemption: GiftRedemption
    payment_method: str
    quoted_total: Decimal

    def settle(self, order: Order) -> None:
        """Weiger een tussentijds gewijzigde prijs; EUR 0 direct naar processing.

        Draait binnen dezelfde transactie als ``create_order``: een afwijking rolt
        order, cadeauregel en binding samen terug. Geen Payment-record bij EUR 0.
        """
        if (order.total > 0) != (self.quoted_total > 0):
            raise CheckoutValidationError(gettext(GIFT_PRICE_CHANGED), 409)
        if order.total <= 0:
            settle_zero_amount_order(order)


def gift_replay_refusal(
    order: Order, credential: GiftCredential, *, recurring: bool
) -> tuple[str, int] | None:
    """Replay van een cadeauorder vraagt dezelfde bestelsleutel én hetzelfde cadeau.

    Een cadeaucode alleen is nooit genoeg: zonder de oorspronkelijke bestelsleutel
    komt de replay hier niet eens. Omgekeerd levert een bestelsleutel met een ander
    of ontbrekend cadeau geen ordergegevens op. Een cadeauorder wordt nooit herhaald.
    """
    # audit: geen gebruikersactie - readonly replaycontrole
    bound_id = (
        GiftGrant.objects.filter(tenant_id=order.tenant_id, order=order)
        .values_list("pk", flat=True)
        .first()
    )
    if bound_id is None:
        return (gettext(GIFT_REPLAY_MISMATCH), 409) if credential.present else None
    if recurring:
        return gettext(GIFT_NO_RECURRING), 400
    if _credential_grant_id(order.tenant, credential) != bound_id:
        return gettext(GIFT_REPLAY_MISMATCH), 409
    return None


def settle_replayed_gift_order(order: Order) -> None:
    """Herstelpad: een al gecommitte EUR 0-cadeauorder die nog pending staat afronden."""
    # audit: geen gebruikersactie - idempotente statusovergang, geen nieuw recht
    if (
        order.total <= 0
        and GiftGrant.objects.filter(tenant_id=order.tenant_id, order=order).exists()
    ):
        settle_zero_amount_order(order)


def _credential_grant_id(tenant: Tenant, credential: GiftCredential) -> int | None:
    if not credential.present or (credential.code and credential.token):
        return None
    try:
        if credential.token:
            return load_gift_token(tenant, credential.token, purpose="checkout").pk
        found: int | None = (
            GiftGrant.objects.filter(tenant=tenant, code_digest=_digest(tenant, credential.code))
            .values_list("pk", flat=True)
            .first()
        )
        return found
    except InvalidGiftCredential:
        return None


def prepare_webshop_gift(
    *, tenant: Tenant, account: CustomerAccount | None, data: dict[str, Any]
) -> WebshopGift | None:
    """Toets cadeau en prijs vóór iedere betaalcontrole; ``None`` zonder cadeau.

    Vangnet naast de serializer (ADR-0002 regel 2): afhalen, geen vaste bestelling,
    geen extra cadeaubrood. Bij een positief saldo gelden de gewone betaalregels.
    """
    # audit: geen gebruikersactie - readonly voorcontrole, verzilveren logt zelf
    credential = gift_credential_from(data)
    if not credential.present:
        return None
    errors = gift_input_errors(
        credential,
        fulfilment_type=data["fulfilment_type"],
        recurring=data.get("recurring_intent") is not None,
    )
    if errors:
        raise CheckoutValidationError(next(iter(errors.values())), 400)
    price_category, slug, location = resolve_checkout_price_context(
        tenant=tenant, account=account, pickup_location_id=data.get("pickup_location_id")
    )
    try:
        quote = build_gift_quote(
            tenant=tenant,
            credential=credential,
            lines=order_line_inputs(data),
            fulfilment_type=data["fulfilment_type"],
            price_category=price_category,
            account=account,
        )
    except GiftQuoteError as exc:
        raise CheckoutValidationError(exc.message, 400) from None
    payment_method = ""
    payment_term_days: int | None = None
    if quote.total > 0:
        payment_method = data.get("payment_method") or ""
        if not payment_method:
            raise CheckoutValidationError(gettext(GIFT_CHOOSE_PAYMENT), 400)
        payment_term_days = validate_checkout_payment(
            tenant=tenant,
            account=account,
            payment_method=payment_method,
            price_category=price_category,
            pickup_location=location,
        )
    return WebshopGift(
        resolution=CheckoutResolution(
            account=account,
            price_category_slug=slug,
            pickup_location=location,
            payment_term_days=payment_term_days,
        ),
        redemption=GiftRedemption(tenant.pk, quote.grant_id, quote.product_id, credential),
        payment_method=payment_method,
        quoted_total=quote.total,
    )
