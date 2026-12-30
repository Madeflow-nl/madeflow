"""Eén tip van de bakker in de orderbevestiging (docs/features/winkelweergave.md)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext

from core.services.host_urls import host_url

if TYPE_CHECKING:
    from branding.models import BrandKit
    from orders.models import Order


def bakker_tip(order: Order, brandkit: BrandKit | None, shop_domain: str) -> dict[str, str] | None:
    """De tip bij het eerste product uit de bestelling dat er een heeft.

    Contract: alleen als ``BrandKit.tip_aan``; een variant leent de tip van zijn
    hoofdproduct. Eén query (de orderregels met product en hoofdproduct). Het
    portret als absolute URL op het winkeldomein (mailclients kennen geen relatief
    pad). ``None`` = geen blok in de mail.
    """
    if brandkit is None or not brandkit.tip_aan:
        return None
    for regel in order.lines.select_related("product__parent").order_by("pk"):
        product: Any = regel.product
        if product is None:
            continue
        tekst = product.tip or (product.parent.tip if product.parent else "")
        if tekst:
            return {
                "kop": _tipkop(brandkit) or gettext("Tip van de bakker"),
                "tekst": tekst,
                "portret_url": _absoluut(brandkit, shop_domain),
            }
    return None


def _tipkop(brandkit: BrandKit) -> str:
    """Tipkop in de taal waarin de mail rendert (COMMIT_75C001), anders de NL-bron.

    Leest alleen dit ene veld via de gedeelde leeskern; de huisstijlinstantie van de mail
    blijft ongemoeid. NL kost geen query.
    """
    from django.utils import translation

    from branding.translation_models import BrandKitTranslation
    from core.language_policy import normalize_language
    from core.services.translated_content import resolve_translations

    taal = normalize_language(translation.get_language()) or "nl"
    if taal == "nl":
        return str(brandkit.tip_kop or "")
    texts = resolve_translations(
        tenant=brandkit.tenant,
        language=taal,
        kind="brandkit",
        sources=[brandkit],
        translation_model=BrandKitTranslation,
        relation="brandkit",
    )
    return str(texts[(brandkit.pk, "tip_kop")].text)


def _absoluut(brandkit: BrandKit, shop_domain: str) -> str:
    if not brandkit.bakker_portret:
        return ""
    url: str = brandkit.bakker_portret.url
    if url.startswith("/") and shop_domain:
        return f"{host_url(shop_domain)}{url}"
    return url
