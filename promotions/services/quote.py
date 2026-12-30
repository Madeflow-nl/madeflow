"""Readonly actiecode-quote: is de code geldig voor dit mandje en wat krijgt de klant.

Een quote verbruikt niets. Verzilveren (in de ordertransactie) controleert alles
opnieuw onder rijlock. Onbekend, verlopen, uitgezet en "vlag uit" geven bewust
exact dezelfde uitkomst, zodat raden niets oplevert.

De quote kijkt nooit naar e-mailadressen: een publieke "al gebruikt"-check zou
verraden wie er met de code besteld heeft (koude blik 13 okt, D). "Al gebruikt"
(state 6) meldt pas het plaatsen van de order.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import get_language, gettext, gettext_noop

from core.models import Tenant
from core.templatetags.core_tags import bedrag
from orders.services.order_line_pricing import _price_product_line
from pricing.utils import quantize_for_display
from products.services.stock_layer import bulk_stock_layers
from promotions.codes import PROMO_CODE_PATTERN, normalize_promo_code
from promotions.models import PromoCode, PromoRedemption

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from orders.models import OrderLine
    from products.models import PriceCategory, Product
    from promotions.services.quote_basket import BasketLine

STATUS_APPLIED = "toegepast"
STATUS_BELOW_THRESHOLD = "onder_drempel"
STATUS_UNKNOWN = "onbekend"
STATUS_SOLD_OUT = "op"

# NL-bron; vertaald op het moment van melden, in de taal van het request (COMMIT_49T020).
PROMO_UNKNOWN = gettext_noop("Deze code kennen we niet of hij is verlopen.")
PROMO_USED = gettext_noop("Deze code heb je al eens gebruikt.")
PROMO_SOLD_OUT = gettext_noop("Helaas, het cadeau is op. De actie is voorbij.")
PROMO_MAX_REACHED = gettext_noop("Deze actie is op.")
PROMO_APPLIED = gettext_noop("%(code)s toegepast: %(product)s cadeau")
PROMO_BELOW_THRESHOLD = gettext_noop(
    "Nog %(verschil)s tot je gratis %(product)s. Vanaf %(drempel)s krijg je hem cadeau."
)


@dataclass(frozen=True)
class PromoQuote:
    """Uitkomst voor het mandje; bevat nooit iets over andere klanten of de teller."""

    status: str
    message: str
    code: str = ""
    product_id: int | None = None
    product_name: str = ""
    product_quantity: int = 1  # stuks van het cadeau; de browser telt ermee voor verzending en dag
    product_image: str = ""
    normal_price_incl: Decimal | None = None
    threshold_incl: Decimal | None = None
    shortfall_incl: Decimal | None = None
    allows_post: bool | None = None  # alleen bij een bekende code; uit = het cadeau alleen afhalen
    # Korting (``promotions.services.quote_discount``); leeg bij een onbekende code.
    kind: str = ""
    discount_incl: Decimal | None = None
    discount_sats: int | None = None
    applies: bool | None = None  # geldt de korting voor de gekozen betaalmethode


def _euro(amount: Decimal) -> str:
    """Bedrag als in de webshop: komma, zonder ",00" bij hele euro's (vanaf € 50)."""
    text = f"{quantize_for_display(amount):.2f}".replace(".", ",")
    return text[:-3] if text.endswith(",00") else text


def _euro_taal(amount: Decimal) -> str:
    """Bedrag in de taal van het request; NL ongewijzigd ("€ 50", "€ 11,60").

    EN/DE/FR volgen de webshopnotatie (COMMIT_46C002) en laten net als NL ",00" weg.
    """
    if (get_language() or "nl")[:2] == "nl":
        return f"€ {_euro(amount)}"
    tekst = bedrag(quantize_for_display(amount))
    return re.sub(r"[.,]00(?=(\s€)?$)", "", tekst)


def reward_display_name(product: Product) -> str:
    """Zoals op factuur en herroeping: "{naam} ({variant})" bij een variant."""
    return f"{product.name} ({product.variant_name})" if product.variant_name else product.name


def reward_image_url(product: Product) -> str:
    """Foto van het cadeau; een variant zonder eigen foto toont die van het hoofdproduct.

    Zelfde terugval als de orderlijst (orders/views/order_list_api.py).
    """
    if product.image:
        return str(product.image.url)
    parent = product.parent
    if parent is not None and parent.image:
        return str(parent.image.url)
    return ""


def resolve_promo(
    tenant: Tenant, code: str, now: datetime | None = None, *, lock: bool = False
) -> PromoCode | None:
    """De actieve, geldige code bij deze tenant, of ``None`` (fail-closed bij vlag uit)."""
    normalized = normalize_promo_code(code)
    if not tenant.promo_codes_enabled or not PROMO_CODE_PATTERN.match(normalized):
        return None
    now = now or timezone.now()
    qs = PromoCode.objects.for_tenant(tenant).filter(
        code=normalized, is_active=True, starts_at__lte=now, ends_at__gt=now
    )
    if lock:
        qs = qs.select_for_update(of=("self",))
    promo: PromoCode | None = qs.select_related(
        "reward_product__vat_category", "reward_product__parent"
    ).first()
    return promo


def promo_field_visible(tenant: Tenant) -> bool:
    """Toont de checkout het veld? Vlag aan en minstens één code die nu geldt (state 1)."""
    # audit: geen gebruikersactie - readonly zichtbaarheid voor de checkout
    if not tenant.promo_codes_enabled:
        return False
    now = timezone.now()
    return bool(
        PromoCode.objects.for_tenant(tenant)
        .filter(is_active=True, starts_at__lte=now, ends_at__gt=now)
        .exists()
    )


def promo_subtotal_incl(lines: Iterable[OrderLine]) -> Decimal:
    """Drempelbedrag (besluit 1a): som incl. btw van de productregels, zonder verzendregel."""
    return sum(
        (
            line.total_price + (line.total_tax or Decimal("0"))
            for line in lines
            if line.product is None or not line.product.is_shipping_fee
        ),
        Decimal("0"),
    )


def promo_reward_available(tenant: Tenant, promo: PromoCode) -> bool:
    """Het cadeau is te bestellen: actief product met btw, en nog vrij onder de voorraadmuur.

    Dezelfde voorraadlaag als ``create_order`` (``bulk_stock_layers``), dus quote en
    bestelling lopen niet uit elkaar. Zonder muur (vlag bakkerij of product uit): geen query.
    """
    product = promo.reward_product
    if (
        product is None
        or not product.is_active
        or product.is_archived
        or product.vat_category is None
    ):
        return False
    laag = bulk_stock_layers([product], tenant).get(product.pk)
    if laag is None:
        return True
    _kind, capaciteit, geclaimd = laag
    return capaciteit - max(0, geclaimd) >= promo.reward_quantity


def promo_max_reached(tenant: Tenant, promo: PromoCode) -> bool:
    """Maximum bereikt: verzilveringen zonder ``released_at``; onbeperkt = geen query."""
    if promo.max_uses is None:
        return False
    used: int = (
        PromoRedemption.objects.for_tenant(tenant)
        .filter(promo=promo, released_at__isnull=True)
        .count()
    )
    return used >= promo.max_uses


def _zonder_plus_tag(email: str) -> str:
    """``naam+iets@domein`` -> ``naam@domein`` (kleine letters); alleen om te vergelijken."""
    lokaal, at, domein = email.strip().lower().rpartition("@")
    return f"{lokaal.split('+', 1)[0]}@{domein}" if at else domein


def promo_already_used(tenant: Tenant, promo: PromoCode, email: str) -> bool:
    """Al verzilverd door dit adres? Zonder adres (kassa) telt alleen het maximum.

    Een ``+tag`` telt niet als ander adres: ``naam+1@`` en ``naam@`` zijn dezelfde
    persoon. Opgeslagen adressen blijven zoals ingevuld; punten tellen wel (per provider).
    """
    if not email.strip():
        return False
    doel = _zonder_plus_tag(email)
    basis, _, domein = doel.rpartition("@")
    kandidaten = (
        PromoRedemption.objects.for_tenant(tenant)
        .filter(
            promo=promo,
            released_at__isnull=True,
            email__istartswith=basis,
            email__iendswith=domein,
        )
        .values_list("email", flat=True)
    )
    return any(_zonder_plus_tag(kandidaat) == doel for kandidaat in kandidaten)


def build_promo_quote(
    *,
    tenant: Tenant,
    code: str,
    subtotal_incl: Decimal,
    price_category: PriceCategory | None,
    payment_method: str | None = None,
) -> PromoQuote:
    """Readonly uitkomst voor het mandje: onbekend, op, onder drempel of toegepast.

    "Op" heeft twee teksten: maximum bereikt ("Deze actie is op.") of cadeauproduct op.
    Een kortingscode takt na "maximum" af naar ``quote_discount`` (met de betaalmethode).
    """
    # audit: geen gebruikersactie - readonly berekening, verbruikt niets
    promo = resolve_promo(tenant, code)
    if promo is None:
        return PromoQuote(status=STATUS_UNKNOWN, message=gettext(PROMO_UNKNOWN))
    post = promo.allows_post
    if promo_max_reached(tenant, promo):
        return PromoQuote(
            status=STATUS_SOLD_OUT,
            message=gettext(PROMO_MAX_REACHED),
            code=promo.code,
            allows_post=post,
            kind=promo.kind,
        )
    if promo.is_discount:
        from promotions.services.quote_discount import build_discount_quote

        return build_discount_quote(tenant, promo, subtotal_incl, payment_method)
    if not promo_reward_available(tenant, promo):
        return PromoQuote(
            status=STATUS_SOLD_OUT,
            message=gettext(PROMO_SOLD_OUT),
            code=promo.code,
            allows_post=post,
        )
    return _quote_for(promo, subtotal_incl, price_category)


def quote_for_basket(
    *,
    tenant: Tenant,
    code: str,
    lines: Sequence[BasketLine],
    price_category: PriceCategory | None,
    account: CustomerAccount | None,
    payment_method: str | None = None,
) -> PromoQuote:
    """Quote voor een mand: subtotaal met opties en tekst-toeslag, zoals het plaatsen.

    Een lege mand mag (de deeplink: alleen het cadeau), subtotaal 0. ``ValueError`` bij
    een onbekend, inactief of verzendproduct in de mand (fail-closed).
    """
    # audit: geen gebruikersactie - readonly berekening voor de checkout
    from promotions.services.quote_basket import basket_subtotal_incl

    subtotal = Decimal("0")
    if lines:
        subtotal = basket_subtotal_incl(tenant, lines, price_category, account)
    return build_promo_quote(
        tenant=tenant,
        code=code,
        subtotal_incl=subtotal,
        price_category=price_category,
        payment_method=payment_method,
    )


def _normal_price_incl(
    product: Product, price_category: PriceCategory | None, quantity: int = 1
) -> Decimal | None:
    """Doorgestreepte prijs van alle cadeaustuks; ``None`` zonder webshopprijs."""
    if price_category is None:
        return None
    try:
        pricing = _price_product_line(product, quantity, price_category)
    except ValidationError:
        return None
    return quantize_for_display(pricing.total_price + pricing.total_tax)


def _quote_for(
    promo: PromoCode, subtotal_incl: Decimal, price_category: PriceCategory | None
) -> PromoQuote:
    product = promo.gift_product()
    name = reward_display_name(product)
    if promo.reward_quantity > 1:
        name = f"{promo.reward_quantity}× {name}"
    normal = _normal_price_incl(product, price_category, promo.reward_quantity)
    threshold = promo.min_amount_incl
    shortfall = max(threshold - subtotal_incl, Decimal("0"))
    if shortfall > 0:
        status = STATUS_BELOW_THRESHOLD
        message = gettext(PROMO_BELOW_THRESHOLD) % {
            "verschil": _euro_taal(shortfall),
            "product": name,
            "drempel": _euro_taal(threshold),
        }
    else:
        status = STATUS_APPLIED
        message = gettext(PROMO_APPLIED) % {"code": promo.code, "product": name}
    return PromoQuote(
        status=status,
        message=message,
        code=promo.code,
        product_id=product.pk,
        product_name=name,
        product_quantity=promo.reward_quantity,
        product_image=reward_image_url(product),
        normal_price_incl=normal,
        threshold_incl=threshold,
        shortfall_incl=quantize_for_display(shortfall),
        allows_post=promo.allows_post,
        kind=promo.kind,
    )
