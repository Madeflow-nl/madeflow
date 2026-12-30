"""Gecontroleerde regels, producten en prijscategorie vóór orderopslag."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from django.db.models import Exists, OuterRef

from accounts.models import CustomerAccount
from core.constants import MAX_QUANTITY_PER_LINE
from core.models import Tenant
from orders.models import PickupLocation
from products.models import PriceCategory, Product

if TYPE_CHECKING:
    from gifts.services.redemption import GiftRedemption
    from orders.services.order_create import OrderLineInput
    from promotions.services.redemption import PromoRedemptionInput


@dataclass(frozen=True)
class PreparedOrderLines:
    checked_lines: list[OrderLineInput]
    products: dict[int, Product]
    price_category: PriceCategory
    promo: PromoRedemptionInput | None


def _validate_pickup(
    pickup_date: date | None,
    pickup_location: PickupLocation | None,
) -> None:
    """Validate pickup order requirements."""
    if not pickup_date:
        raise ValueError("pickup_date is required for pickup orders")
    if not pickup_location:
        raise ValueError("pickup_location is required for pickup orders")


def _validate_lines(lines: list[OrderLineInput]) -> None:
    """Validate order lines: non-empty and within the per-line quantity cap.

    The quantity cap is a fail-closed net for callers that bypass the
    checkout serializer (backoffice-kassa, management commands, shell).
    """
    if not lines:
        raise ValueError("Order must have at least one line")
    for line in lines:
        # XOR: een regel is OF een product-regel OF een vrije regel, nooit beide/geen.
        if (line.product_id is None) == (line.free_amount is None):
            raise ValueError("Een orderregel is OF een product OF een vrij bedrag, niet beide.")
        if type(line.quantity) is not int or line.quantity < 1:
            raise ValueError("Aantal moet een positief geheel getal zijn.")
        if line.quantity > MAX_QUANTITY_PER_LINE:
            raise ValueError(f"Aantal per regel mag maximaal {MAX_QUANTITY_PER_LINE} zijn.")


def _get_price_category(slug: str, tenant: Tenant) -> PriceCategory:
    """Get price category by slug, scoped to tenant."""
    try:
        return PriceCategory.objects.for_tenant(tenant).get(slug=slug)  # type: ignore[no-any-return]
    except PriceCategory.DoesNotExist:
        raise ValueError(f"Price category '{slug}' not found") from None


def _get_product(product_id: int, tenant: Tenant) -> Product:
    """Get active product by ID, scoped to tenant."""
    # Varianten-check in dezelfde query (Exists), geen extra query per regel.
    # Zie products/services/bestelbaar.py voor de regel en waarom hij zo smal is.
    # tenant-unscoped: correlated subquery op het tenant-gescoopte product hieronder
    actieve_varianten = Product.objects.filter(
        parent_id=OuterRef("pk"), is_active=True, is_archived=False
    )
    try:
        product = (
            Product.objects.for_tenant(tenant)
            .annotate(
                heeft_variant=Exists(actieve_varianten),
                heeft_voorraad_variant=Exists(actieve_varianten.filter(houd_voorraad=True)),
            )
            .get(pk=product_id)
        )
    except Product.DoesNotExist:
        raise ValueError(f"Product {product_id} not found") from None

    if not product.is_active:
        raise ValueError(f"Product '{product.name}' is not active")

    # Een hoofdproduct met varianten wordt niet los verkocht: de klant kiest een
    # variant, en voorraad en prijs horen bij die variant (sinds 28 sep 2026). Zo
    # glipt een gemanipuleerd mandje niet langs de voorraadmuur van de varianten.
    if product.heeft_voorraad_variant or (product.alleen_via_varianten and product.heeft_variant):
        from products.services.bestelbaar import HOOFDPRODUCT_NIET_BESTELBAAR

        raise ValueError(HOOFDPRODUCT_NIET_BESTELBAAR.format(naam=product.name))

    if not product.vat_category:
        raise ValueError(
            f"Product '{product.name}' heeft geen BTW-categorie. "
            f"Stel deze in via Producten > {product.name} > bewerken."
        )

    return product  # type: ignore[no-any-return]


def _lines_with_gift(
    lines: list[OrderLineInput], gift: GiftRedemption | None
) -> list[OrderLineInput]:
    if gift is None:
        return lines
    from gifts.services.redemption import gift_capacity_line

    return [*lines, gift_capacity_line(gift)]


def _lines_with_promo(
    checked: list[OrderLineInput],
    products: dict[int, Product],
    promo: PromoRedemptionInput | None,
    **context: Any,
) -> tuple[list[OrderLineInput], PromoRedemptionInput | None]:
    """Het cadeau telt alleen mee als de mand de drempel haalt (docs/features/actiecodes.md)."""
    if promo is None:
        return checked, None
    from promotions.services.redemption import promo_capacity_line, promo_for_order

    promo = promo_for_order(promo, products=products, **context)
    if promo is None or promo.product_id is None:  # kortingscode: geen extra regel
        return checked, promo
    products.setdefault(promo.product_id, _get_product(promo.product_id, context["tenant"]))
    return [*checked, promo_capacity_line(promo)], promo


def prepare_order_lines(
    *,
    tenant: Tenant,
    lines: list[OrderLineInput],
    fulfilment_type: str,
    price_category_slug: str = "retail",
    pickup_date: date | None = None,
    pickup_location: PickupLocation | None = None,
    account: CustomerAccount | None = None,
    gift: GiftRedemption | None = None,
    promo: PromoRedemptionInput | None = None,
) -> PreparedOrderLines:
    """Bewaar validatievolgorde en scheid gecontroleerde van te schrijven regels.

    Cadeau/promo tellen mee voor beschikbaarheid en capaciteit; de caller blijft
    alleen de oorspronkelijke regels schrijven en verzilvert daarna apart.
    """
    # Validation. De cadeau-eenheid telt mee voor alle product- en capaciteitschecks.
    checked_lines = _lines_with_gift(lines, gift)
    if promo is not None:
        from promotions.services.redemption import require_promo_without_gift

        require_promo_without_gift(promo, has_gift=gift is not None)
    if checked_lines or promo is None:  # alleen het actiecode-cadeau: na _lines_with_promo
        _validate_lines(checked_lines)

    if fulfilment_type == "pickup":
        _validate_pickup(pickup_date, pickup_location)

    # Validate all products upfront (vrije regels hebben geen product -> overslaan)
    products: dict[int, Product] = {}
    for line in checked_lines:
        if line.product_id is not None:
            products[line.product_id] = _get_product(line.product_id, tenant)

    price_category = _get_price_category(price_category_slug, tenant)
    checked_lines, promo = _lines_with_promo(
        checked_lines,
        products,
        promo,
        tenant=tenant,
        lines=lines,
        price_category=price_category,
        account=account,
    )
    _validate_lines(checked_lines)  # alleen-cadeau onder de drempel blijft leeg: geweigerd

    return PreparedOrderLines(checked_lines, products, price_category, promo)
