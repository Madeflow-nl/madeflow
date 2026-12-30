from __future__ import annotations

from typing import Any

from django.db.models import Q
from django.http import HttpRequest, HttpResponse, HttpResponsePermanentRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie

from core.models import Tenant
from products.models import PriceCategory, Product
from products.services.translated_content import toon_vertaald
from shop.seo import (
    build_local_business_jsonld,
    build_meta_context,
    build_product_jsonld,
    voorbestelbaar_vanaf,
)
from shop.services.homepage_service import build_shop_home_context, winkelprijs
from shop.services.winkel_toegang import canonieke_basis
from shop.services.winkeloverzicht import zichtbare_producten

# User-Agent patterns for social media crawlers and search bots
CRAWLER_PATTERNS = (
    "facebookexternalhit",
    "Twitterbot",
    "WhatsApp",
    "LinkedInBot",
    "Slackbot",
    "Googlebot",
    "bingbot",
    "Baiduspider",
    "Applebot",
    "TelegramBot",
    "PinterestBot",
)


def _is_crawler(request: HttpRequest) -> bool:
    """Check if the request comes from a known crawler/bot."""
    user_agent = request.META.get("HTTP_USER_AGENT", "")
    return any(pattern.lower() in user_agent.lower() for pattern in CRAWLER_PATTERNS)


def _winkelpagina_adres(request: HttpRequest, product_id: int) -> str:
    """Het nieuwe adres van een product (of de ouder van een variant), of leeg."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if not tenant.winkelpaginas_aan:
        return ""
    product = (
        Product.objects.for_tenant(tenant).filter(pk=product_id).select_related("parent").first()
    )
    if product is None:
        return ""
    hoofd = product.parent or product
    if not hoofd.slug or not zichtbare_producten(tenant).filter(pk=hoofd.pk).exists():
        return ""
    return f"{canonieke_basis(request, tenant)}{reverse('shop-winkel-product', args=[hoofd.slug])}"


def product_detail(request: HttpRequest, product_id: int) -> HttpResponse:
    """
    Product detail page - server-side rendered for OG meta tags.

    For crawlers (social media bots, search engines), serves full HTML with OG tags.
    For human users, redirects to the products page with deep link parameter.
    """
    # Winkelpagina's aan: het oude adres verhuist met een 301 naar /winkel/<slug>/.
    nieuw = _winkelpagina_adres(request, product_id)
    if nieuw:
        return HttpResponsePermanentRedirect(nieuw)
    # Redirect human users to the products page with deep link
    if not _is_crawler(request):
        return redirect(f"{reverse('shop-products')}?product={product_id}")

    # Crawlers get the server-side rendered page with OG tags
    tenant = request.tenant  # type: ignore[attr-defined]
    product = get_object_or_404(
        Product.objects.for_tenant(tenant)
        .select_related("vat_category")
        .filter(
            # Een recept per mail heeft geen prijsrij; met pdf staat het in de winkel.
            Q(prices__category__is_default=True, prices__is_available=True)
            | (Q(is_digitaal=True) & ~Q(download_bestand="")),
            is_active=True,
            is_shipping_fee=False,
        )
        .distinct()
        # Verberg-buiten-periode geldt ook voor crawlers (geen datum-context).
        .visible_for_customer(),
        id=product_id,
    )
    toon_vertaald(tenant=tenant, language=request.LANGUAGE_CODE, products=[product])
    default_cat = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    retail_price = winkelprijs(product.get_default_price(), product, default_cat)

    product_desc = product.effective_short_description or f"Bestel {product.name} bij {tenant.name}"
    image_url = (
        f"{request.scheme}://{request.get_host()}{product.image.url}" if product.image else ""
    )
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix=product.name,
        description=product_desc,
        og_type="product",
        og_image_url=image_url,
    )

    jsonld_data = ""
    if retail_price:
        jsonld_data = build_product_jsonld(
            product_name=product.name,
            product_description=product.effective_long_description,
            product_image_url=image_url,
            product_price=retail_price,
            canonical_url=meta["meta_canonical_url"],
            tenant_name=tenant.name,
            in_stock=product.is_active,
            vanaf=voorbestelbaar_vanaf(product),
        )

    return render(
        request,
        "webshop/product_detail.html",
        {**meta, "product": product, "retail_price": retail_price, "jsonld_data": jsonld_data},
    )


def _vertaal_instructies(request: HttpRequest, tenant: Tenant, context: dict[str, Any]) -> None:
    """FAQ, openingstijden en bezorgteksten in de taal van de bezoeker (COMMIT_44C001).

    Alleen weergave: de builder blijft request-vrij (ook voor de onboarding-preview, die NL
    toont); hier worden de gedeelde lijsten vertaald en de bezorgteksten vervangen.
    """
    from shop.services.translated_content import toon_vertaalde_instructies, winkelteksten

    language = request.LANGUAGE_CODE
    context["faq_items"] = list(context["faq_items"])
    context["pickup_locations"] = list(context["pickup_locations"])
    toon_vertaalde_instructies(
        tenant=tenant,
        language=language,
        faq_items=context["faq_items"],
        locations=context["pickup_locations"],
    )
    # Uitleg van de uitgelichte producten; de naam blijft letterlijk (COMMIT_44C002).
    toon_vertaald(tenant=tenant, language=language, products=context["featured_products"])
    teksten = winkelteksten(tenant=tenant, language=language)
    for veld in ("delivery_area_text", "delivery_day_text"):
        context[veld] = teksten[veld].text
    context["bezorgtekst_nl"] = teksten["delivery_area_text"].fallback


def _vertaal_huisstijl(
    request: HttpRequest, tenant: Tenant, brandkit: Any, context: dict[str, Any]
) -> None:
    """Hero en "Over ons" in de taal van de bezoeker; alleen weergave (COMMIT_45)."""
    from branding.services.translated_content import toon_vertaalde_huisstijl

    toon_vertaalde_huisstijl(
        tenant=tenant, language=request.LANGUAGE_CODE, brandkit=brandkit, request=request
    )
    for veld in ("hero_title", "about_photo_caption", "about_heading", "about_text"):
        context[veld] = getattr(brandkit, veld)
    if brandkit.about_link_text:
        context["about_link_text"] = brandkit.about_link_text
    context["about_text_nl"] = "about_text" in brandkit.nl_terugval


@ensure_csrf_cookie
def homepage(request: HttpRequest) -> HttpResponse:
    """Homepage - server-side rendered voor SEO + performance.

    Module modus: redirect naar assortiment (geen eigen landingspagina).
    """
    from branding.models import BrandKit
    from pages.models import Page

    tenant = request.tenant  # type: ignore[attr-defined]
    if tenant.hosting_mode == Tenant.HOSTING_MODULE:
        has_landing = Page.objects.filter(
            tenant=tenant,
            is_landing=True,
            is_active=True,
        ).exists()
        if not has_landing:
            return redirect("shop-order-landing" if tenant.webshop_dag_vooraf else "shop-products")

    # Request-vrije content via de gedeelde single source (anti-drift met de
    # onboarding-preview-route, COMMIT_2).
    context = build_shop_home_context(tenant)
    _vertaal_instructies(request, tenant, context)

    # Request-afhankelijke SEO blijft hier (host/scheme). BrandKit.load cachet
    # per tenant, dus dit is een cache-hit (geen extra query).
    brandkit = BrandKit.load(tenant)
    _vertaal_huisstijl(request, tenant, brandkit, context)
    tagline = brandkit.hero_title or brandkit.tagline or "Bestel online"
    logo_url = (
        f"{request.scheme}://{request.get_host()}{brandkit.logo.url}" if brandkit.logo else ""
    )
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        description=f"Bestel online bij {tenant.name}. {tagline}",
        og_image_url=logo_url,
    )

    # Override meta_description from system page if available
    page_meta = (
        Page.objects.filter(tenant=tenant, slug="home", is_active=True)
        .values("meta_description")
        .first()
    )
    if page_meta and page_meta["meta_description"]:
        meta["meta_description"] = page_meta["meta_description"][:160]

    jsonld_data = build_local_business_jsonld(
        tenant=tenant,
        logo_url=logo_url,
        review_score=context["review_score"],
        review_count=context["review_count"],
    )

    context.update({**meta, "jsonld_data": jsonld_data})
    # Welke opmaak, hangt af van de vlag op de tenant: uit is de bestaande
    # webshop-huid, aan is het website-thema. Zelfde context voor allebei, dus
    # build_shop_home_context blijft de enige bron.
    template = (
        "webshop/thema/homepage.html" if tenant.website_theme_enabled else "webshop/homepage.html"
    )
    # Ontwerpen en maatwerk (docs/features/website-stekkerdoos.md): alleen binnen het thema.
    # Kiest het niet het gewone thema-sjabloon, dan leest het alleen de stekkerdoos.
    if tenant.website_theme_enabled:
        from shop.services.ontwerpen import kies_sjabloon
        from shop.services.site import site_gegevens

        template = kies_sjabloon(tenant, brandkit.website_ontwerp, "homepage.html")
        if template != "webshop/thema/homepage.html":
            context["site"] = site_gegevens(tenant, request.LANGUAGE_CODE)
    return render(request, template, context)
