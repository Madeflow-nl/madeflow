"""Readonly cadeauquote: exact één gratis eenheid van het vaste cadeauproduct.

Quote en definitieve bestelling delen deze regels en dezelfde prijsfuncties
(``_price_product_line`` voor betaalde regels, ``price_gift_unit`` voor de gratis
eenheid, ``compute_totals`` voor het totaal). Een quote reserveert of verbruikt
niets; definitief bestellen controleert het recht opnieuw onder rijlock.

Een cadeaucode geeft uitsluitend prijsrecht: de uitkomst bevat geen adres,
naam, gever, order of betaallink. Alleen de doelgebonden checkouttoken uit de
persoonlijke mail bewijst de mailbox; die krijgt e-mailadres en voornaam van het
recht mee (``contact``) om de checkout vooraf in te vullen.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext, gettext_noop

from core.models import Tenant
from gifts.models import GiftGrant
from gifts.services.credentials import InvalidGiftCredential, _digest, load_gift_token
from orders.services.order_line_pricing import LinePricing, _price_product_line, price_gift_unit
from pricing.vat import compute_totals
from products.models import PriceCategory, Product

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from orders.services.order_create import OrderLineInput

# NL-bron; vertaald waar de tekst naar de klant gaat (`GiftQuoteError`, 49T017).
GIFT_INVALID = gettext_noop("Deze cadeaucode is ongeldig of verlopen.")
GIFT_USED = gettext_noop("Deze cadeaucode is al gebruikt.")
GIFT_PICKUP_ONLY = gettext_noop("Een cadeaubroodje kun je alleen afhalen.")
GIFT_NOT_HERE = gettext_noop(
    "Een cadeaucode kun je alleen bij een gewone webshopbestelling gebruiken."
)
GIFT_NO_EXTRA = gettext_noop(
    "Het cadeaubroodje zetten we er zelf bij. Een extra cadeaubroodje kun je niet bestellen."
)
GIFT_NO_RECURRING = gettext_noop("Een bestelling met een cadeau kan geen vaste bestelling worden.")
GIFT_PRODUCT_GONE = gettext_noop("Een of meer producten zijn niet (meer) te bestellen.")


class GiftQuoteError(ValueError):
    """Neutrale afwijzing; ``reason`` is een vaste code voor de interface.

    ``message`` staat in de actieve taal (49T017); een onbekende tekst blijft zoals hij is.
    """

    def __init__(self, message: str, reason: str = "invalid") -> None:
        message = gettext(message)
        self.message = message
        self.reason = reason
        super().__init__(message)


@dataclass(frozen=True)
class GiftCredential:
    """Precies één van beide: handmatig ingetikte code of checkouttoken uit de mail."""

    code: str = ""
    token: str = ""

    @property
    def present(self) -> bool:
        return bool(self.code or self.token)


@dataclass(frozen=True)
class GiftQuoteLine:
    product_id: int
    name: str
    quantity: int
    total_incl: Decimal
    is_gift: bool


@dataclass(frozen=True)
class GiftContact:
    """Voorinvulling voor de checkout; alleen na een geldige checkouttoken."""

    email: str
    first_name: str


@dataclass(frozen=True)
class GiftQuote:
    """Interne uitkomst. ``grant_id`` is privé en gaat nooit naar de browser.

    ``contact`` is alleen gevuld bij een checkouttoken, nooit bij een ingetikte code.
    """

    grant_id: int
    product_id: int
    product_name: str
    product_image: str
    expires_at: datetime
    lines: tuple[GiftQuoteLine, ...]
    total: Decimal
    fingerprint: str
    contact: GiftContact | None = None


def gift_input_errors(
    credential: GiftCredential, *, fulfilment_type: str, recurring: bool
) -> dict[str, str]:
    """Meerveldregel voor buitendeur (serializer) én service: leeg = in orde."""
    if not credential.present:
        return {}
    if credential.code and credential.token:
        return {"gift_code": gettext(GIFT_INVALID)}
    if fulfilment_type != "pickup":
        return {"fulfilment_type": gettext(GIFT_PICKUP_ONLY)}
    if recurring:
        return {"recurring_intent": gettext(GIFT_NO_RECURRING)}
    return {}


def resolve_gift_grant(
    tenant: Tenant, credential: GiftCredential, *, lock: bool = False
) -> GiftGrant:
    """Zoek het geldige, ongebruikte recht bij deze tenant; ``lock`` voor verzilveren.

    Fouten zijn neutraal en bevatten geen code, token of persoonsgegeven.
    Maximaal twee queries (token: handtekening plus rijcontrole).
    """
    if not credential.present or (credential.code and credential.token):
        raise GiftQuoteError(GIFT_INVALID)
    grant_filter: dict[str, object]
    try:
        if credential.token:
            grant_filter = {"pk": load_gift_token(tenant, credential.token, purpose="checkout").pk}
        else:
            grant_filter = {"code_digest": _digest(tenant, credential.code)}
    except InvalidGiftCredential:
        raise GiftQuoteError(GIFT_INVALID) from None
    now = timezone.now()
    qs = GiftGrant.objects.filter(
        tenant=tenant, issued_at__lte=now, expires_at__gt=now, **grant_filter
    ).select_related("product__vat_category")
    if lock:
        qs = qs.select_for_update(of=("self",))
    grant: GiftGrant | None = qs.first()
    if grant is None:
        raise GiftQuoteError(GIFT_INVALID)
    if grant.order_id is not None:
        raise GiftQuoteError(GIFT_USED, "used")
    product = grant.product
    if (
        product.tenant_id != tenant.pk
        or not product.is_active
        or product.is_archived
        or product.vat_category is None
    ):
        raise GiftQuoteError(GIFT_NOT_HERE, "unavailable")
    return grant


def require_gift_order_context(
    grant: GiftGrant,
    lines: list[OrderLineInput],
    *,
    fulfilment_type: str,
    price_category: PriceCategory | None,
) -> None:
    """Service-vangnet: afhalen, consumentenprijzen, geen extra cadeaubrood of boeking."""
    if fulfilment_type != "pickup":
        raise GiftQuoteError(GIFT_PICKUP_ONLY, "pickup")
    if price_category is None or not price_category.display_incl_vat:
        raise GiftQuoteError(GIFT_NOT_HERE, "unavailable")
    gift_ids = {grant.product_id, grant.product.parent_id} - {None}
    if any(line.product_id is None or line.product_id in gift_ids for line in lines):
        raise GiftQuoteError(GIFT_NO_EXTRA, "extra")


def build_gift_quote(
    *,
    tenant: Tenant,
    credential: GiftCredential,
    lines: list[OrderLineInput],
    fulfilment_type: str,
    price_category: PriceCategory | None,
    account: CustomerAccount | None,
) -> GiftQuote:
    """Readonly prijsopgave met exact één gratis eenheid en betaalde overige regels."""
    # audit: geen gebruikersactie - readonly prijsopgave, verbruikt niets
    grant = resolve_gift_grant(tenant, credential)
    require_gift_order_context(
        grant, lines, fulfilment_type=fulfilment_type, price_category=price_category
    )
    assert price_category is not None
    products = _paid_products(tenant, lines)
    priced: list[tuple[LinePricing, Product, int, bool]] = [
        (price_gift_unit(grant.product, price_category), grant.product, 1, True)
    ]
    try:
        for line in lines:
            assert line.product_id is not None
            product = products[line.product_id]
            priced.append(
                (
                    _price_product_line(
                        product,
                        line.quantity,
                        price_category,
                        line.selected_option_ids,
                        line.custom_text,
                        account,
                    ),
                    product,
                    line.quantity,
                    False,
                )
            )
    except (ValidationError, ValueError) as exc:
        message = exc.messages[0] if isinstance(exc, ValidationError) else str(exc)
        raise GiftQuoteError(message, "product") from None
    quote = _quote(grant, lines, fulfilment_type, price_category, priced)
    if not credential.token:
        return quote  # codebezit geeft nooit persoonsgegevens
    return replace(quote, contact=GiftContact(email=grant.email, first_name=grant.first_name))


def _paid_products(tenant: Tenant, lines: list[OrderLineInput]) -> dict[int, Product]:
    ids = {line.product_id for line in lines if line.product_id is not None}
    if not ids:
        return {}
    found = {
        product.pk: product
        for product in Product.objects.for_tenant(tenant)
        .filter(pk__in=ids, is_active=True, is_archived=False)
        .exclude(pk__in=Product.objects.for_tenant(tenant).kassa_only().values("pk"))
        .select_related("vat_category", "parent")
        if product.vat_category is not None
    }
    if set(found) != ids:
        raise GiftQuoteError(GIFT_PRODUCT_GONE, "product")
    return found


def _quote(
    grant: GiftGrant,
    lines: list[OrderLineInput],
    fulfilment_type: str,
    price_category: PriceCategory,
    priced: list[tuple[LinePricing, Product, int, bool]],
) -> GiftQuote:
    incl = price_category.display_incl_vat
    quote_lines = tuple(
        GiftQuoteLine(
            product_id=product.pk,
            name=product.name,
            quantity=quantity,
            total_incl=pricing.total_price + pricing.total_tax,
            is_gift=is_gift,
        )
        for pricing, product, quantity, is_gift in priced
    )
    _excl, _vat, total = compute_totals(
        [
            (p.total_price + p.total_tax if incl else p.total_price, p.tax_rate)
            for p, _prod, _qty, _gift in priced
        ],
        prices_include_vat=incl,
    )
    total = total.quantize(Decimal("0.01"))
    payload = json.dumps(
        {
            "grant": grant.pk,
            "fulfilment": fulfilment_type,
            "category": price_category.pk,
            "lines": sorted(
                [
                    line.product_id,
                    line.quantity,
                    sorted(line.selected_option_ids),
                    line.custom_text or "",
                ]
                for line in lines
            ),
            "total": str(total),
        },
        sort_keys=True,
    )
    return GiftQuote(
        grant_id=grant.pk,
        product_id=grant.product_id,
        product_name=grant.product.name,
        product_image=grant.product.image.url if grant.product.image else "",
        expires_at=grant.expires_at,
        lines=quote_lines,
        total=total,
        fingerprint=salted_hmac("gift-quote-v1", payload).hexdigest()[:32],
    )
