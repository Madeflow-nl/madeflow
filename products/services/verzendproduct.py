"""Verzendproduct per verzendsoort (docs/features/verzenden-per-post.md).

Waarheids-contract: één actief verzendproduct per soort per tenant (afgedwongen
door de constraint ``uniq_actief_verzendproduct_per_soort``); deze module is de
enige plek die het verzendproduct kiest. Nooit ``.first()`` op
``is_shipping_fee=True`` zonder soort: ``Product`` sorteert op naam, dus een
tweede verzendproduct ("Brievenbuspakje") zou anders op alfabet winnen.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from pricing.utils import incl_to_excl
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from products.services.pricing_write import set_product_price

if TYPE_CHECKING:
    from core.models import Tenant

VERZENDSOORTEN: tuple[str, ...] = ("bezorgen", "pakket", "brievenbuspakje", "retourlabel")

# SKU en naam van de verzendproducten die deze module zelf aanmaakt. Het
# bezorgen-product ("SHIP-001", "Verzendkosten") komt uit ensure_shipping_product.
_NIEUW: dict[str, tuple[str, str]] = {
    "pakket": ("SHIP-PAKKET", "Pakket"),
    "brievenbuspakje": ("SHIP-BRIEF", "Brievenbuspakje"),
    "retourlabel": ("SHIP-RETOUR", "Retourlabel"),
}
# Startprijs incl btw per soort (besluit 6 okt 2026: retourlabel EUR 8,95).
_STARTPRIJS_INCL: dict[str, Decimal] = {"retourlabel": Decimal("8.95")}


def _controleer_soort(soort: str) -> None:
    if soort not in VERZENDSOORTEN:
        raise ValueError(f"Onbekende verzendsoort: {soort!r}")


def verzendproduct_voor(tenant: Tenant, soort: str) -> Product | None:
    """Het actieve verzendproduct van deze soort, of ``None`` als er geen is.

    Fail-closed: een onbekende soort is een ``ValueError``, nooit een stille
    terugval op een willekeurig verzendproduct. Eigen ``order_by("pk")``, niet
    leunen op ``Meta.ordering``.
    """
    _controleer_soort(soort)
    return (  # type: ignore[no-any-return]
        Product.objects.for_tenant(tenant)
        .filter(is_shipping_fee=True, is_active=True, shipping_kind=soort)
        .select_related("vat_category")
        .order_by("pk")
        .first()
    )


def ensure_verzendproduct(tenant: Tenant, soort: str) -> Product:
    """Zorg dat er een verzendproduct voor ``pakket`` of ``brievenbuspakje`` is.

    Btw Laag: verzendkosten volgen de hoofdlevering (levensmiddelen, besluit 28 sep
    2026). Retail-prijs 0 tot de bakker hem instelt. Idempotent. ``bezorgen`` is
    de bron van ``ensure_shipping_product`` (``SHIP-001``) en wordt hier geweigerd.
    """
    # audit: geen gebruikersactie - bootstrap, de aanroeper (instellingen) logt
    _controleer_soort(soort)
    if soort not in _NIEUW:
        raise ValueError("Het bezorgen-verzendproduct komt uit ensure_shipping_product.")
    sku, naam = _NIEUW[soort]
    laag, _ = VatCategory.objects.get_or_create(
        tenant=tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.09")}
    )
    retail, _ = PriceCategory.objects.get_or_create(
        tenant=tenant, slug="retail", defaults={"name": "Retail", "display_incl_vat": True}
    )
    product, _ = Product.objects.get_or_create(
        tenant=tenant,
        sku=sku,
        defaults={
            "name": naam,
            "vat_category": laag,
            "is_shipping_fee": True,
            "shipping_kind": soort,
            "is_active": True,
        },
    )
    # tenant-unscoped: prijs van het zojuist tenant-gescoopte verzendproduct
    if not ProductPrice.objects.filter(product=product, category=retail).exists():
        # Via de prijs-deur; een bestaande prijs van de bakker blijft staan.
        start = _STARTPRIJS_INCL.get(soort, Decimal("0.00"))
        set_product_price(product, retail, price_excl=incl_to_excl(start, laag.rate))
    return product


# Toeslag kleine bestelling (docs/features/kleine-bestelling-toeslag.md). Bewust geen
# verzendsoort in VERZENDSOORTEN: hij hoort niet in de post-quote of de verzend-instellingen.
TOESLAG_SOORT = "kleine_bestelling"
_TOESLAG_SKU = "SHIP-TOESLAG"
_TOESLAG_NAAM = "Toeslag kleine bestelling"


def ensure_toeslagproduct(tenant: Tenant) -> Product:
    """Het product voor de regel "Toeslag kleine bestelling", idempotent.

    ``is_shipping_fee=True`` zodat productie, picklijst, catalogus en nabestellen hem
    al als niet-bakproduct behandelen. Btw Laag, net als de bezorgkosten (besluit 28
    sep 2026). Geen ``ProductPrice``: het bedrag komt van het klantaccount.
    """
    # audit: geen gebruikersactie - bootstrap, de order-aanmaak logt
    laag, _ = VatCategory.objects.get_or_create(
        tenant=tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.09")}
    )
    product, _ = Product.objects.get_or_create(
        tenant=tenant,
        sku=_TOESLAG_SKU,
        defaults={
            "name": _TOESLAG_NAAM,
            "vat_category": laag,
            "is_shipping_fee": True,
            "shipping_kind": TOESLAG_SOORT,
            "is_active": True,
        },
    )
    return product
