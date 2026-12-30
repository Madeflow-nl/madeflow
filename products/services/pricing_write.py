"""Service-laag write-pad voor product-prijzen.

Single source of truth voor `ProductPrice`-schrijfacties. View en serializer
roepen deze service, niet direct `ProductPrice.objects.create/save`. Dit
voldoet aan ADR-0006 Regel 4 (service-deur met witte lijst) en aan
ADR-0002 Regel 2 (business rule fail-closed in service-laag).

Dual-payload-tolerantie: accepteert zowel `price_excl` (legacy) als
`price_incl` (nieuw, voor display_incl_vat=True categorieen). Bij beide
gestuurd heeft `price_incl` voorrang en wordt een warning gelogd.
"""

from __future__ import annotations

import logging
from decimal import Decimal

from pricing.utils import incl_to_excl
from products.models import PriceCategory, Product, ProductPrice

logger = logging.getLogger(__name__)


def _cascade_derived_prices(product: Product, category: PriceCategory) -> None:
    """Herbereken afgeleide categorieen voor dit product vanaf de net-geschreven basis.

    Fail-closed write-deur cascade (ADR-0002 Regel 2): als `category` de
    `source_category` is van een of meer afgeleide categorieen, materialiseert
    deze functie die afgeleide prijzen voor *exact dit product*. Door expliciet
    `products=[product]` mee te geven werkt dit ook voor een variant, die anders
    door de default `parent__isnull=True`-queryset van materialize zou worden
    overgeslagen. Idempotent: bestaande handmatige overrides blijven behouden.
    """
    from pricing.materialization import materialize_derived_prices

    derived_categories = PriceCategory.objects.filter(
        tenant=product.tenant, source_category_id=category.pk
    )
    for derived_category in derived_categories:
        materialize_derived_prices(derived_category, products=[product])


def clear_product_price(product: Product, category: PriceCategory) -> bool:
    """Verwijder de eigen prijs van een product voor een categorie (terug naar erven).

    Voor optie C: een variant valt na "overnemen" terug op het hoofdproduct via
    `resolve_price`. Twee gevallen, zodat de prijsfamilie consistent blijft:

    - `category` is een **basis** (source van afgeleiden): verwijder ook de eigen
      afgeleide prijzen van dit product in die familie, zodat de hele familie weer
      erft i.p.v. een afgeleide prijs te houden die nergens meer op rekent.
    - `category` is **afgeleid**: verwijder de override en hermaterialiseer vanaf
      de eigen basis. Heeft het product een eigen basisprijs -> afgeleide =
      basis - korting; geen eigen basis -> niets, dus erven van het hoofdproduct.

    Returns True als er een eigen prijs voor `category` bestond (voor changelog).
    Tenant-veilig: `product` is al tenant-scoped door de caller.
    """
    from pricing.materialization import materialize_derived_prices

    existed = ProductPrice.objects.filter(product=product, category=category).exists()
    ProductPrice.objects.filter(product=product, category=category).delete()

    if category.source_category_id is None:
        # Basis: ruim de eigen afgeleide prijzen in deze familie ook op.
        ProductPrice.objects.filter(
            product=product, category__source_category_id=category.pk
        ).delete()
    else:
        # Afgeleid: herbereken vanaf de (eventueel nog eigen) basis van dit product.
        materialize_derived_prices(category, products=[product])

    return existed


def set_product_price(
    product: Product,
    category: PriceCategory,
    *,
    price_incl: Decimal | None = None,
    price_excl: Decimal | None = None,
    is_available: bool = True,
    is_manually_set: bool | None = None,
) -> tuple[ProductPrice, Decimal | None]:
    """Schrijf of update een ProductPrice via de service-deur.

    Returns (product_price, old_price). `old_price` is None bij create,
    de oude excl-waarde bij update. Caller (view) gebruikt dit voor
    changelog-audit.

    Cross-field business rule (ADR-0002 Regel 2):
    - display_incl_vat=True: price_incl is verplicht.
    - display_incl_vat=False: price_excl is verplicht.
    - Beide ingevuld: voorrang voor de canon-keuze, log warning.
    - Geen van beide: raise ValueError.

    Voor B2C (display_incl_vat=True) doet de service `incl_to_excl()`
    conversie zodat de excl-storage 6-decimal precision behoudt.
    """
    if price_incl is None and price_excl is None:
        raise ValueError("Geen prijs opgegeven (price_incl of price_excl vereist).")

    if price_incl is not None and price_excl is not None:
        logger.warning(
            "set_product_price: dual-payload voor product=%s category=%s; "
            "voorrang volgens category.display_incl_vat=%s",
            product.pk,
            category.pk,
            category.display_incl_vat,
        )

    if category.display_incl_vat:
        if price_incl is not None:
            # B2C nieuwe vorm: converteer via incl_to_excl (canon).
            vat_rate = product.vat_category.rate if product.vat_category else Decimal("0")
            final_excl = incl_to_excl(price_incl, vat_rate)
        else:
            # B2C legacy vorm: oude JS-client stuurt al excl-afgerond (price-veld).
            # Accepteer als legacy storage tijdens rolling-deploy-venster (ADR-0006 Regel 3).
            # Geen incl_to_excl-conversie, gewoon padding naar 6-decimal.
            assert price_excl is not None  # by earlier XOR check
            final_excl = price_excl.quantize(Decimal("0.000001"))
    else:
        if price_excl is None:
            # B2B met alleen price_incl: ongebruikelijk maar tolerant. Treat as excl.
            assert price_incl is not None
            final_excl = price_incl.quantize(Decimal("0.000001"))
        else:
            # B2B: storage canon is excl, pad naar 6-decimal voor consistentie.
            final_excl = price_excl.quantize(Decimal("0.000001"))

    if final_excl < 0:
        raise ValueError("Prijs mag niet negatief zijn.")

    existing = ProductPrice.objects.filter(product=product, category=category).first()
    if existing:
        old_price = existing.price
        existing.price = final_excl
        existing.is_available = is_available
        if is_manually_set is not None:
            existing.is_manually_set = is_manually_set
        elif category.source_category_id is not None:
            # Auto-mark manually set when overriding a derived category
            existing.is_manually_set = True
        existing.save(update_fields=["price", "is_available", "is_manually_set", "updated_at"])
        _cascade_derived_prices(product, category)
        return existing, old_price

    new_pp = ProductPrice.objects.create(
        product=product,
        category=category,
        price=final_excl,
        is_available=is_available,
        is_manually_set=(
            is_manually_set
            if is_manually_set is not None
            else category.source_category_id is not None
        ),
    )
    _cascade_derived_prices(product, category)
    return new_pp, None
