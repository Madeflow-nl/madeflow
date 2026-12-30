"""SEO helpers voor de webshop."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from django.http import HttpRequest
from django.utils import timezone

from core.models import Tenant
from products.models import Product

# JSON-LD wordt met |safe in een <script type="application/ld+json">-blok
# gerenderd. json.dumps() escapet </script> NIET, dus een tenant-bestuurbare
# string (productnaam, omschrijving, bedrijfsnaam) kan uit de scripttag breken
# en code uitvoeren bij bezoekers (stored XSS). We escapen <, > en & naar hun
# \uXXXX-vorm - exact wat Django's json_script doet. De JSON-LD blijft geldig
# (parsers decoderen \uXXXX terug) en het script-type blijft behouden.
_JSONLD_ESCAPES = {
    ord("<"): "\\u003c",
    ord(">"): "\\u003e",
    ord("&"): "\\u0026",
}


def _safe_jsonld_dumps(data: dict[str, Any]) -> str:
    """json.dumps met <, >, & geescaped zodat de output veilig in een
    <script>-blok kan zonder uit te breken."""
    return json.dumps(data, ensure_ascii=False).translate(_JSONLD_ESCAPES)


def zelfde_als(tenant: Tenant) -> list[str]:
    """De openbare profielen van de bakkerij voor ``sameAs``: socials en het Wikidata-item."""
    return [
        url
        for url in (
            tenant.social_instagram,
            tenant.social_facebook,
            tenant.social_tiktok,
            tenant.wikidata_url,
        )
        if url
    ]


def organisatie_jsonld(tenant: Tenant) -> dict[str, Any]:
    """De bakkerij als ``Organization``, met ``sameAs`` als er profielen zijn."""
    data: dict[str, Any] = {"@type": "Organization", "name": tenant.name}
    if profielen := zelfde_als(tenant):
        data["sameAs"] = profielen
    return data


def is_indexable_shop_host(tenant: Tenant, host: str) -> bool:
    """True alleen op het canonieke, geverifieerde live-domein van de tenant.

    Elke tenant is altijd óók bereikbaar op zijn staging-spiegel
    (``{slug}.madeflow.nl``, altijd geregistreerd) en een demo draait op
    ``demo.madeflow.nl``. Die spiegels mogen nooit in een zoekmachine belanden:
    een nog-niet-live of demo-winkel zou anders als duplicate content onder
    madeflow.nl indexeren. Indexeerbaar is daarom alleen een niet-demo-tenant met
    een geverifieerd eigen domein, en alleen wanneer het request ook op dat
    domein binnenkomt. Dit is de single source voor zowel robots.txt als de
    ``noindex``-meta (context processor ``seo_indexing``).

    ``host`` mag een poort bevatten (``example.com:8000``); die wordt genegeerd.
    """
    if tenant.is_demo or tenant.winkel_dicht:
        return False
    if not (tenant.domain and tenant.domain_verified):
        return False
    from core.hostnames import website_domein

    kale_host = host.split(":")[0]
    return kale_host in {tenant.get_shop_domain(), website_domein(tenant)} - {""}


def build_meta_context(
    *,
    request: HttpRequest,
    tenant: Tenant,
    title_suffix: str = "",
    description: str = "",
    og_type: str = "website",
    og_image_url: str = "",
    noindex: bool = False,
) -> dict[str, Any]:
    """
    Bouw meta context dict voor webshop templates.

    De title wordt: "{title_suffix} | {tenant.name}" of alleen "{tenant.name}"; wordt dat te
    lang, dan valt de winkelnaam weg (``shop.zoektekst.paginatitel``). De description wordt op
    een hele zin of een heel woord ingekort (``shop.zoektekst.knip``).
    Canonical URL is altijd absoluut met https.
    """
    # Canonical alleen op het geverifieerde eigen domein; anders self-referential
    # naar de host waar het request echt op binnenkomt. Een tenant zonder
    # geverifieerd domein (staging, demo) wees via get_shop_url() naar zijn
    # {slug}.madeflow.nl-staging-adres, maar dat heeft niet altijd DNS (de demo
    # draait op demo.madeflow.nl, niet op {slug}.madeflow.nl) -> dode canonical +
    # 404 bij Google. Deze tenants staan toch op noindex ([[is_indexable_shop_host]]).
    from core.hostnames import website_domein

    website = website_domein(tenant)
    if website and request.get_host().split(":")[0] == website:
        # De website op het hoofddomein is canoniek voor zijn eigen pagina's.
        base_url = f"https://{website}"
    elif tenant.domain and tenant.domain_verified:
        base_url = tenant.get_shop_url()
    else:
        base_url = f"{request.scheme}://{request.get_host()}"
    canonical = f"{base_url}{request.path}"

    from shop.zoektekst import knip, paginatitel

    return {
        "meta_title": paginatitel(title_suffix, tenant.name),
        "meta_description": knip(description) if description else "",
        "meta_canonical_url": canonical,
        "meta_og_type": og_type,
        "meta_og_image": og_image_url,
        "meta_noindex": noindex,
    }


def build_local_business_jsonld(
    *,
    tenant: Tenant,
    logo_url: str = "",
    review_score: str = "",
    review_count: int = 0,
) -> str:
    """
    LocalBusiness (Bakery) JSON-LD voor de homepage.

    Bevat adresgegevens als die op de Tenant staan.
    Bevat AggregateRating als reviews actief zijn.
    """
    data: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "Bakery",
        "name": tenant.name,
        "url": f"{tenant.get_shop_url()}/" if tenant.domain else "",
    }

    if tenant.company_phone:
        data["telephone"] = tenant.company_phone

    if tenant.company_address:
        address: dict[str, str] = {
            "@type": "PostalAddress",
            "streetAddress": tenant.company_address,
            "addressCountry": "NL",
        }
        if tenant.company_city:
            address["addressLocality"] = tenant.company_city
        if tenant.company_postcode:
            address["postalCode"] = tenant.company_postcode
        data["address"] = address

    if logo_url:
        data["image"] = logo_url

    data["priceRange"] = "€€"

    if profielen := zelfde_als(tenant):
        data["sameAs"] = profielen

    if review_score and review_count > 0:
        data["aggregateRating"] = {
            "@type": "AggregateRating",
            "ratingValue": review_score,
            "reviewCount": str(review_count),
        }

    return _safe_jsonld_dumps(data)


def voorbestelbaar_vanaf(*producten: Product, vandaag: date | None = None) -> date | None:
    """De eerste besteldag als die nog moet komen (kerststol vanaf 1 december), anders None.

    Bij een zak van een hoofdproduct telt de laatste startdatum van de twee: pas dan is
    de zak echt te bestellen. Google en Merchant Center willen dan "voorbestelling" met
    die datum in plaats van "op voorraad".
    """
    dag = vandaag or timezone.localdate()
    starts = [p.available_from for p in producten if p.available_from and p.available_from > dag]
    return max(starts) if starts else None


def offer_jsonld(
    *,
    url: str,
    prijs: Decimal | str,
    op_voorraad: bool = True,
    gram: int | None = None,
    per_kg: Decimal | None = None,
    vanaf: date | None = None,
) -> dict[str, Any]:
    """Eén ``Offer`` (merchant listings vereisen Offer, geen AggregateOffer), met prijs per kg.

    ``vanaf`` (zie ``voorbestelbaar_vanaf``) maakt er een voorbestelling van met startdatum.
    """
    if not op_voorraad:
        beschikbaarheid = "https://schema.org/OutOfStock"
    elif vanaf:
        beschikbaarheid = "https://schema.org/PreOrder"
    else:
        beschikbaarheid = "https://schema.org/InStock"
    offer: dict[str, Any] = {
        "@type": "Offer",
        "url": url,
        "priceCurrency": "EUR",
        "price": str(prijs),
        "itemCondition": "https://schema.org/NewCondition",
        "availability": beschikbaarheid,
    }
    if vanaf and op_voorraad:
        offer["availabilityStarts"] = vanaf.isoformat()
    if gram and per_kg is not None:
        offer["priceSpecification"] = {
            "@type": "UnitPriceSpecification",
            "price": str(per_kg),
            "priceCurrency": "EUR",
            "referenceQuantity": {"@type": "QuantitativeValue", "value": 1, "unitCode": "KGM"},
        }
    return offer


def build_product_jsonld(
    *,
    product_name: str,
    product_description: str,
    product_image_url: str,
    product_price: Decimal | str,
    canonical_url: str,
    tenant_name: str,
    in_stock: bool = True,
    vanaf: date | None = None,
) -> str:
    """Product JSON-LD voor de productdetail pagina."""
    data: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": product_name,
        "brand": {
            "@type": "Brand",
            "name": tenant_name,
        },
        "offers": offer_jsonld(
            url=canonical_url, prijs=product_price, op_voorraad=in_stock, vanaf=vanaf
        ),
    }

    if product_description:
        data["description"] = product_description

    if product_image_url:
        data["image"] = product_image_url

    return _safe_jsonld_dumps(data)
