"""Price-update payload processor voor ProductViewSet.

Extractie uit `_process_prices` op `ProductViewSet` om api/views/product_mgmt.py
onder 400 regels te houden (ADR-0001 + COMMIT_05-spec). Behandelt parsing van
dual-payload (`price` legacy + `price_incl` nieuw) en delegeert storage naar
`products.services.pricing_write.set_product_price`. ChangeLog-audit blijft
hier omdat audit een view-laag concern is.

Zie ADR-0006 voor de canon-regel en dual-payload-tolerantie.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from rest_framework.exceptions import ValidationError as DRFValidationError

from pricing.utils import quantize_for_display
from products.models import PriceCategory, Product, ProductChangeLog, ProductPrice
from products.services.pricing_write import clear_product_price, set_product_price


def _decimal_or_none(raw: Any, field: str) -> Decimal | None:
    """Parse raw payload-waarde naar Decimal of None.

    Accepteert string (met komma of punt), Decimal of None. Raise
    DRFValidationError onder `prices`-key bij ongeldige of negatieve waarde.
    """
    if raw is None or raw == "":
        return None
    try:
        value = Decimal(str(raw).replace(",", "."))
    except Exception as exc:
        raise DRFValidationError({"prices": f"Ongeldige {field}: {raw}"}) from exc
    if value < 0:
        raise DRFValidationError({"prices": f"{field} mag niet negatief zijn."})
    return value


def _flatten_payload(request_data: Any) -> list[dict[str, Any]]:
    """Combineer beide payload-vormen tot een lijst van entries.

    - Array-vorm: `{"prices": [{...}, {...}]}` -> return as-is.
    - Flat-vorm: `{"category": id, "price"|"price_incl": ...}` -> wrap to single entry.
    """
    prices_data: list[dict[str, Any]] = request_data.get("prices", [])
    category_id = request_data.get("category")
    if category_id and not prices_data:
        prices_data = [
            {
                "category": category_id,
                "price": request_data.get("price"),
                "price_incl": request_data.get("price_incl"),
                "is_available": request_data.get("is_available", True),
            }
        ]
    return prices_data


def _log_price_change(
    product: Product,
    user: User,
    category_name: str,
    *,
    new_price: Decimal | None = None,
    old_price: Decimal | None = None,
    new_is_available: bool | None = None,
    old_is_available: bool | None = None,
) -> None:
    """Schrijf een ProductChangeLog-entry voor een prijs- of availability-wijziging."""
    changes: dict[str, Any] = {"category": category_name}
    if new_price is not None:
        changes["new_price"] = str(quantize_for_display(new_price))
    if old_price is not None:
        changes["old_price"] = str(quantize_for_display(old_price))
    if new_is_available is not None:
        changes["new_is_available"] = new_is_available
    if old_is_available is not None:
        changes["old_is_available"] = old_is_available
    ProductChangeLog.objects.create(
        product=product, user=user, action="price_changed", changes=changes
    )


def process_price_payload(request_data: Any, product: Product, user: User) -> None:
    """Process price-update payload uit een view-request.

    Dual-payload-tolerantie (ADR-0006 Regel 3): `price` (legacy excl) en
    `price_incl` (nieuw) worden beide geaccepteerd. Service-laag kiest op
    basis van `category.display_incl_vat`. Schrijft ProductChangeLog.

    De derived-price cascade leeft in de write-deur
    (`set_product_price._cascade_derived_prices`, COMMIT_2); deze processor
    triggert dus zelf geen materialisatie meer.
    """
    prices_data = _flatten_payload(request_data)
    if not prices_data:
        return

    for entry in prices_data:
        # Optie C "overnemen van product": verwijder de eigen prijs -> erven.
        if entry.get("inherit"):
            _process_inherit(entry, product, user)
            continue

        price_id = entry.get("id")
        is_available = entry.get("is_available", True)
        price_excl_decimal = _decimal_or_none(entry.get("price"), "price")
        price_incl_decimal = _decimal_or_none(entry.get("price_incl"), "price_incl")

        if price_id:
            _process_existing(
                price_id,
                product,
                user,
                price_excl_decimal,
                price_incl_decimal,
                is_available,
            )
        else:
            _process_new(
                entry,
                product,
                user,
                price_excl_decimal,
                price_incl_decimal,
                is_available,
            )


def _process_inherit(entry: dict[str, Any], product: Product, user: User) -> None:
    """Verwijder de eigen prijs voor een categorie (optie C: terug naar erven)."""
    cat_id = entry.get("category")
    if not cat_id:
        raise DRFValidationError({"prices": "Categorie is verplicht om over te nemen."})
    try:
        category = PriceCategory.objects.get(pk=cat_id, tenant=product.tenant)
    except PriceCategory.DoesNotExist as exc:
        raise DRFValidationError({"prices": f"Prijscategorie {cat_id} niet gevonden."}) from exc

    if clear_product_price(product, category):
        ProductChangeLog.objects.create(
            product=product,
            user=user,
            action="price_changed",
            changes={"category": category.name, "inherited": True},
        )


def _process_existing(
    price_id: int,
    product: Product,
    user: User,
    price_excl: Decimal | None,
    price_incl: Decimal | None,
    is_available: Any,
) -> None:
    """Update een bestaande ProductPrice (price-update of availability-only)."""
    try:
        pp_existing = ProductPrice.objects.get(pk=price_id, product=product)
    except ProductPrice.DoesNotExist as exc:
        raise DRFValidationError({"prices": f"Prijs {price_id} niet gevonden."}) from exc

    new_avail = bool(is_available) if is_available is not None else True

    # Availability-only: geen prijs-waarde gestuurd
    if price_excl is None and price_incl is None:
        if new_avail != pp_existing.is_available:
            old_avail = pp_existing.is_available
            pp_existing.is_available = new_avail
            pp_existing.save(update_fields=["is_available", "updated_at"])
            _log_price_change(
                product,
                user,
                pp_existing.category.name,
                old_is_available=old_avail,
                new_is_available=new_avail,
            )
        return

    try:
        pp, old_price = set_product_price(
            product,
            pp_existing.category,
            price_incl=price_incl,
            price_excl=price_excl,
            is_available=new_avail,
        )
    except ValueError as exc:
        raise DRFValidationError({"prices": str(exc)}) from exc

    if old_price != pp.price or pp.is_available != new_avail:
        _log_price_change(
            product,
            user,
            pp.category.name,
            new_price=pp.price,
            old_price=old_price,
            new_is_available=pp.is_available,
        )


def _process_new(
    entry: dict[str, Any],
    product: Product,
    user: User,
    price_excl: Decimal | None,
    price_incl: Decimal | None,
    is_available: Any,
) -> None:
    """Maak een nieuwe ProductPrice via de service-deur."""
    cat_id = entry.get("category")
    if not cat_id:
        raise DRFValidationError({"prices": "Categorie is verplicht voor nieuwe prijs."})

    try:
        category = PriceCategory.objects.get(pk=cat_id, tenant=product.tenant, is_active=True)
    except PriceCategory.DoesNotExist as exc:
        raise DRFValidationError(
            {"prices": f"Prijscategorie {cat_id} niet gevonden of niet actief."}
        ) from exc

    if price_excl is None and price_incl is None:
        raise DRFValidationError({"prices": "Prijs is verplicht voor nieuwe prijs."})

    try:
        pp, _ = set_product_price(
            product,
            category,
            price_incl=price_incl,
            price_excl=price_excl,
            is_available=bool(is_available),
        )
    except ValueError as exc:
        raise DRFValidationError({"prices": str(exc)}) from exc

    _log_price_change(
        product,
        user,
        category.name,
        new_price=pp.price,
        new_is_available=pp.is_available,
    )
