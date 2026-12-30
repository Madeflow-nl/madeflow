"""Markup van de winkelpagina's (docs/features/winkelpaginas.md, "Markup").

``ProductGroup`` met per zak een ``Product`` en een ``Offer`` (Google merchant listings en
product-variants), plus ``BreadcrumbList``. Alles uit dezelfde ``Productpagina`` als de
zichtbare pagina, dus dezelfde prijs en dezelfde feiten. Geen bio-certificering
(``hasCertification`` geldt bij Google alleen voor energielabels) en geen ``FAQPage``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from shop.seo import _safe_jsonld_dumps, offer_jsonld, voorbestelbaar_vanaf
from shop.services.winkelverzending import (
    geen_retour_jsonld,
    niet_verzonden_jsonld,
    retour_jsonld,
    verzend_jsonld,
)

if TYPE_CHECKING:
    from core.models import Tenant
    from products.models import Product
    from shop.services.productpagina import Productpagina, Zak
    from shop.services.winkelverzending import Verzendbeleid


def kruimelpad_jsonld(kruimels: list[tuple[str, str]]) -> dict[str, Any]:
    """``BreadcrumbList`` uit (naam, adres)-paren, ook voor de receptpagina."""
    return {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": naam, "item": adres}
            for i, (naam, adres) in enumerate(kruimels, start=1)
        ],
    }


def _met_beleid(
    offer: dict[str, Any], hoofd: Product, zak: Zak, beleid: Verzendbeleid | None
) -> dict[str, Any]:
    """Verzend- en retourbeleid op de Offer.

    Een zak die per post kan krijgt tarief, levertijd en 14 dagen bedenktijd; vers brood en gebak
    (``niet_per_post``) krijgt "gaat niet per post" en "retour niet mogelijk" (Search Console,
    13 nov: "Missing field shippingDetails / hasMerchantReturnPolicy").
    """
    if zak.prijs is None:
        return offer
    if hoofd.niet_per_post:
        offer["shippingDetails"] = niet_verzonden_jsonld()
        offer["hasMerchantReturnPolicy"] = geen_retour_jsonld()
        return offer
    if beleid is None:
        return offer
    kosten = beleid.kosten(hoofd, zak.product, zak.prijs)
    if kosten is not None:
        offer["shippingDetails"] = verzend_jsonld(kosten, beleid.levertijd(hoofd, zak.product))
        offer["hasMerchantReturnPolicy"] = retour_jsonld(beleid)
    return offer


def _variant(
    zak: Zak,
    groep: dict[str, Any],
    url: str,
    beeld: str,
    hoofd: Product,
    beleid: Verzendbeleid | None,
) -> dict[str, Any] | None:
    if zak.prijs is None:
        return None
    variant: dict[str, Any] = {
        "@type": "Product",
        "name": f"{groep['name']} {zak.label}".strip(),
        "url": f"{url}?gewicht={zak.sleutel}",
        "offers": _met_beleid(
            offer_jsonld(
                url=f"{url}?gewicht={zak.sleutel}",
                prijs=zak.prijs,
                op_voorraad=zak.product.is_active,
                gram=zak.product.weight_grams,
                per_kg=zak.per_kg,
                vanaf=voorbestelbaar_vanaf(hoofd, zak.product),
            ),
            hoofd,
            zak,
            beleid,
        ),
    }
    if groep.get("description"):
        # Google keurt elke zak apart en wil daar een omschrijving ("Missing field
        # description", Search Console 9 nov): die van het product.
        variant["description"] = groep["description"]
    if zak.product.sku:
        variant["sku"] = zak.product.sku
    if zak.product.weight_grams:
        variant["weight"] = {
            "@type": "QuantitativeValue",
            "value": zak.product.weight_grams,
            "unitCode": "GRM",
        }
    if beeld:
        variant["image"] = beeld
    return variant


def winkel_product_jsonld(
    pagina: Productpagina,
    *,
    url: str,
    beeld: str,
    tenant: Tenant,
    kruimels: list[tuple[str, str]],
    beleid: Verzendbeleid | None = None,
) -> str:
    """De volledige JSON-LD voor ``/winkel/<slug>/`` als veilige string voor een script-blok."""
    product = pagina.product
    groep: dict[str, Any] = {
        "@type": "ProductGroup",
        "@id": f"{url}#product",
        "name": product.name,
        "url": url,
        "brand": {"@type": "Brand", "name": tenant.name},
        "productGroupID": product.sku or product.slug or str(product.pk),
    }
    beschrijving = product.description or product.effective_short_description
    if beschrijving:
        groep["description"] = beschrijving
    if beeld:
        groep["image"] = beeld
    if product.bio_landbouw == "nl":
        groep["countryOfOrigin"] = {"@type": "Country", "name": "NL"}
    if pagina.kenmerken:
        groep["additionalProperty"] = [
            {"@type": "PropertyValue", "name": k["sleutel"], "value": k["waarde"]}
            for k in pagina.kenmerken
        ]
    if pagina.beoordeling:
        groep["aggregateRating"] = {
            "@type": "AggregateRating",
            "ratingValue": str(pagina.beoordeling["gemiddelde"]),
            "ratingCount": pagina.beoordeling["aantal"],
            "bestRating": 5,
            "worstRating": 1,
        }
    varianten = [v for z in pagina.zakken if (v := _variant(z, groep, url, beeld, product, beleid))]
    if not varianten and pagina.beoordeling:
        groep["@type"] = "Product"  # met echte sterren is een Product ook zonder prijs geldig
    elif not varianten:
        # Geen prijs (nu niet leverbaar, gratis recept zonder inhoud): Google keurt een
        # Product zonder offers af als kritieke fout ("hasVariant.offers, review of
        # aggregateRating"), dus dan alleen het kruimelpad.
        return _safe_jsonld_dumps(
            {"@context": "https://schema.org", "@graph": [kruimelpad_jsonld(kruimels)]}
        )
    if len(varianten) > 1:
        groep["variesBy"] = ["https://schema.org/weight"]
        groep["hasVariant"] = varianten
    elif varianten:
        # Eén zak: een gewoon Product met één Offer, geen groep.
        enkel = varianten[0]
        groep["@type"] = "Product"
        groep["offers"] = enkel["offers"]
        for veld in ("sku", "weight"):
            if veld in enkel:
                groep[veld] = enkel[veld]
    return _safe_jsonld_dumps(
        {"@context": "https://schema.org", "@graph": [groep, kruimelpad_jsonld(kruimels)]}
    )


def overzicht_beschrijving(winkelnaam: str, categorienamen: list[str], *, bio: bool = False) -> str:
    """Metabeschrijving van ``/winkel/`` uit de zichtbare categorieën (hele zin, NL).

    ``bio``: de bakkerij heeft een geldig eigen certificaat en er staan producten in de winkel
    die biologisch mogen heten (view, ``bio_producten``); zelfde woorden als de voet.
    """
    staart = (
        "Biologisch gecertificeerd, met herkomst, prijzen en recepten."
        if bio
        else "Met herkomst, prijzen en recepten."
    )
    if not categorienamen:
        if bio:
            return f"De winkel van {winkelnaam}. {staart}"
        return f"De winkel van {winkelnaam}, met herkomst, prijzen en recepten."
    namen = ", ".join(n.lower() for n in categorienamen[:4])
    return f"De winkel van {winkelnaam}: {namen}. {staart}"


def winkeloverzicht_jsonld(
    *,
    url: str,
    titel: str,
    kruimels: list[tuple[str, str]],
    categorieen: list[tuple[str, str]],
) -> str:
    """``/winkel/`` als ``CollectionPage`` met de categorieën als ``ItemList`` (naam, adres)."""
    pagina = {
        "@type": "CollectionPage",
        "@id": f"{url}#winkel",
        "name": titel,
        "url": url,
        "inLanguage": "nl",
        "mainEntity": {
            "@type": "ItemList",
            "itemListElement": [
                {"@type": "ListItem", "position": i, "name": naam, "url": adres}
                for i, (naam, adres) in enumerate(categorieen, start=1)
            ],
        },
    }
    return _safe_jsonld_dumps(
        {"@context": "https://schema.org", "@graph": [pagina, kruimelpad_jsonld(kruimels)]}
    )
