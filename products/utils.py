"""Utility functions for product management."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils.text import Truncator

from products.models import PriceCategory, Product, ProductPrice, VatCategory


def truncate_chars_word_boundary(text: str, n: int) -> str:
    """Kort tekst af op woordgrens met ' ...' suffix bij overschrijding.

    Retourneert lege string voor lege input. Niet voor HTML.
    """
    if not text:
        return ""
    return Truncator(text).chars(n, html=False, truncate=" ...")


def ensure_shipping_product(tenant: Any = None) -> Product:
    """Ensure a shipping fee product exists with a retail price.

    Creates the required VatCategory ("hoog", 21%) and PriceCategory ("retail")
    if they don't exist yet. Then creates the shipping Product and a retail
    ProductPrice of €0.00.

    This function is idempotent: calling it multiple times is safe.

    Returns:
        The shipping fee Product instance.
    """
    vat_lookup: dict[str, Any] = {"slug": "hoog"}
    vat_defaults: dict[str, Any] = {"name": "Hoog", "rate": Decimal("0.21")}
    if tenant:
        vat_lookup["tenant"] = tenant
        vat_defaults["tenant"] = tenant
    # tenant-unscoped: bootstrap-helper, tenant in lookup indien gezet
    vat_hoog, _ = VatCategory.objects.get_or_create(
        **vat_lookup,
        defaults=vat_defaults,
    )

    get_or_create_kwargs: dict[str, Any] = {"slug": "retail"}
    defaults: dict[str, Any] = {"name": "Retail", "display_incl_vat": True}
    if tenant:
        get_or_create_kwargs["tenant"] = tenant
        defaults["tenant"] = tenant
    # tenant-unscoped: bootstrap-helper, tenant in lookup indien gezet
    retail, _ = PriceCategory.objects.get_or_create(
        **get_or_create_kwargs,
        defaults=defaults,
    )

    product_kwargs: dict[str, Any] = {"sku": "SHIP-001"}
    product_defaults: dict[str, Any] = {
        "name": "Verzendkosten",
        "vat_category": vat_hoog,
        "is_shipping_fee": True,
        "is_active": True,
    }
    if tenant:
        product_kwargs["tenant"] = tenant
        product_defaults["tenant"] = tenant
    # tenant-unscoped: bootstrap-helper, tenant in lookup indien gezet
    shipping, _ = Product.objects.get_or_create(
        **product_kwargs,
        defaults=product_defaults,
    )

    ProductPrice.objects.get_or_create(
        product=shipping,
        category=retail,
        defaults={"price": Decimal("0.00")},
    )

    return shipping
