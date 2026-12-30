from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.translation import gettext

from core.decorators import requires_tenant
from core.models import Tenant
from shop.defaults import DEFAULT_COOKIES, DEFAULT_PRIVACY, DEFAULT_TERMS
from shop.seo import build_meta_context


def _juridisch(
    request: HttpRequest, tenant: Tenant, soort: str, titel: str, standaard: str
) -> tuple[str, str, dict[str, bool]]:
    """Titel en tekst van een juridische pagina in de taal van de bezoeker (COMMIT_44).

    Eigen tekst van de bakkerij gaat via de vertaling met NL-terugval; zonder eigen tekst
    blijft de standaardtekst. `titel_nl`/`inhoud_nl` zeggen of het getoonde Nederlands is.
    Een onaangepaste standaardtitel van het model (NL-terugval op precies die waarde) is
    vaste platformtekst en volgt de vertaalde `titel` (44T006).
    """
    from shop.services.translated_content import winkelteksten

    teksten = winkelteksten(tenant=tenant, language=request.LANGUAGE_CODE)
    veld = f"legal_{soort}_title"
    eigen_titel = teksten[veld]
    eigen_tekst = teksten[f"legal_{soort}_content"]
    anders = request.LANGUAGE_CODE != "nl"
    standaardtitel = eigen_titel.language == "nl" and (
        getattr(tenant, veld) == getattr(Tenant._meta.get_field(veld), "default", None)
    )
    eigen = "" if standaardtitel else eigen_titel.text
    return (
        eigen or titel,
        eigen_tekst.text or standaard,
        {
            "titel_nl": anders and bool(eigen) and (eigen_titel.language == "nl"),
            "inhoud_nl": anders and (eigen_tekst.language == "nl"),
        },
    )


@requires_tenant
def privacy(request: HttpRequest, tenant: Tenant) -> HttpResponse:
    """Privacy policy page."""
    title, content, nl = _juridisch(
        request, tenant, "privacy", gettext("Privacyverklaring"), DEFAULT_PRIVACY
    )
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix=title,
        description=f"Privacyverklaring van {tenant.name}.",
    )

    # Cloudflare Turnstile (invisible mode) verplicht een verwijzing naar het
    # Turnstile Privacy Addendum in de zichtbare privacyverklaring. Turnstile
    # draait platformbreed zodra de site-key gezet is, dus tonen we het blokje
    # alleen dan (geen loze claim in dev of als de bescherming uit staat).
    show_turnstile_notice = bool(getattr(settings, "TURNSTILE_SITE_KEY", ""))

    return render(
        request,
        "webshop/legal.html",
        {
            **meta,
            "page_title": title,
            "legal_content": content,
            **nl,
            "show_turnstile_notice": show_turnstile_notice,
        },
    )


@requires_tenant
def terms(request: HttpRequest, tenant: Tenant) -> HttpResponse:
    """Terms and conditions page."""
    title, content, nl = _juridisch(
        request, tenant, "terms", gettext("Algemene voorwaarden"), DEFAULT_TERMS
    )
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix=title,
        description=f"Algemene voorwaarden van {tenant.name}.",
    )

    return render(
        request,
        "webshop/legal.html",
        {
            **meta,
            "page_title": title,
            "legal_content": content,
            **nl,
        },
    )


@requires_tenant
def cookies(request: HttpRequest, tenant: Tenant) -> HttpResponse:
    """Cookie policy page."""
    title, content, nl = _juridisch(
        request, tenant, "cookies", gettext("Cookiebeleid"), DEFAULT_COOKIES
    )
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix=title,
        description=f"Cookiebeleid van {tenant.name}.",
    )

    return render(
        request,
        "webshop/legal.html",
        {
            **meta,
            "page_title": title,
            "legal_content": content,
            **nl,
        },
    )


@requires_tenant
def about(request: HttpRequest, tenant: Tenant) -> HttpResponse:
    """About page with bakery story."""
    from branding.models import BrandKit
    from branding.services.translated_content import toon_vertaalde_huisstijl

    brandkit = BrandKit.load(tenant)
    # "Over ons"-tekst in de taal van de bezoeker; alleen weergave (COMMIT_45).
    toon_vertaalde_huisstijl(
        tenant=tenant, language=request.LANGUAGE_CODE, brandkit=brandkit, request=request
    )
    about_desc = brandkit.about_text[:160] if brandkit.about_text else f"Over {tenant.name}"
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix="Over ons",
        description=about_desc,
    )

    return render(
        request,
        "webshop/about.html",
        {
            **meta,
            "about_text": brandkit.about_text,
            "about_text_nl": "about_text" in getattr(brandkit, "nl_terugval", ()),
            "about_image": brandkit.about_image,
            "tenant": tenant,
        },
    )
