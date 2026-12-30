"""Winkelpagina's op het eigen domein van de bakkerij (docs/features/winkelpaginas.md, "Proxy").

Bij een bestelmodule-winkel (``hosting_mode == "module"``) staan de winkelpagina's op het
hoofddomein (bakkerij.example/winkel/...), via de reverse proxy van die website. MadeFlow
herkent zo'n verzoek aan een geheime header. Zonder geldige header op het bestel-domein volgt
een 301 naar het hoofddomein, zodat dezelfde pagina nooit op twee adressen staat. Het doel komt
alleen uit de tenant, nooit uit de request: geen open redirect.
"""

from __future__ import annotations

import hmac
import re

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponsePermanentRedirect

from core.models import Tenant
from core.services.host_urls import host_url

HEADER = "HTTP_X_WEBSITE_PROXY"


def publiek_domein(tenant: Tenant) -> str:
    """Het domein waar de winkelpagina's horen, of leeg als dat het bestel-domein zelf is.

    Leeg ook als de bakkerij de pagina's in de webshop zet (``winkel_op_hoofddomein`` uit,
    ADR-0016): dan wijzen canonical, feed, sitemap, IndexNow en robots naar het bestel-domein.
    """
    if not tenant.winkel_op_hoofddomein:
        return ""
    if tenant.hosting_mode == "module" and tenant.domain and tenant.domain_verified:
        return tenant.domain.lower()
    return ""


def via_proxy(request: HttpRequest) -> bool:
    """True als de request de geheime proxy-header heeft (vergelijking in constante tijd)."""
    token = str(getattr(settings, "WINKEL_PROXY_TOKEN", "") or "")
    gekregen = str(request.META.get(HEADER, ""))
    if not token or not gekregen:
        return False
    return hmac.compare_digest(gekregen.encode(), token.encode())


def doorsturen_naar_publiek(
    request: HttpRequest, tenant: Tenant
) -> HttpResponsePermanentRedirect | None:
    """301 naar waar deze pagina hoort; None = hier serveren.

    Schakelaar aan (ADR-0015): alles buiten de proxy gaat naar het hoofddomein. Schakelaar uit
    (ADR-0016): een verzoek dat nog via de oude proxy binnenkomt gaat naar het bestel-domein,
    zodat de omschakeling in elke volgorde zonder lus werkt. De 301 krijgt een begrensde
    browsercache: zet iemand de schakelaar terug, dan blijft een oude 301 niet eeuwig hangen
    (anders sturen website en webshop elkaar heen en weer).
    """
    domein = publiek_domein(tenant)
    if not domein:
        if via_proxy(request) and not tenant.winkel_op_hoofddomein:
            return _tijdelijk_bewaard(
                f"https://{tenant.get_shop_domain()}{request.get_full_path()}"
            )
        return None
    if request.get_host().split(":")[0].lower() == domein or via_proxy(request):
        return None
    return _tijdelijk_bewaard(f"https://{domein}{request.get_full_path()}")


BEWAAR_301 = "public, max-age=3600"


def _tijdelijk_bewaard(doel: str) -> HttpResponsePermanentRedirect:
    antwoord = HttpResponsePermanentRedirect(doel)
    antwoord["Cache-Control"] = BEWAAR_301
    return antwoord


def canonieke_basis(request: HttpRequest, tenant: Tenant) -> str:
    """https://<publiek domein>, of het adres waarop de request binnenkwam."""
    domein = publiek_domein(tenant)
    return f"https://{domein}" if domein else f"https://{request.get_host()}"


def canonieke_basis_voor_tenant(tenant: Tenant) -> str:
    """Zelfde als ``canonieke_basis``, zonder request (cron, signalen): publiek of webshopdomein."""
    domein = publiek_domein(tenant)
    if domein:
        return f"https://{domein}"
    if tenant.domain and tenant.domain_verified:
        return host_url(tenant.get_shop_domain())
    return ""


# Paden die via de proxy op het hoofddomein bestaan; al het andere (assets, media, bestellen,
# inloggen) staat alleen op het bestel-domein en krijgt daar een absoluut adres.
OP_HOOFDDOMEIN = ("/winkel/",)
_LOKAAL_ADRES = re.compile(r'(\s(?:href|src|action)=")(/(?!/)[^"]*)"')


def bestel_basis(tenant: Tenant) -> str:
    """https://<bestel-domein>: waar assets, media en de bestelflow van deze tenant staan."""
    return host_url(tenant.get_shop_domain())


def maak_absoluut(html: str, basis: str) -> str:
    """Lokale links buiten de winkel absoluut maken op ``basis``; ``/`` en ``/winkel/`` blijven."""

    def vervang(treffer: re.Match[str]) -> str:
        pad = treffer.group(2)
        if pad == "/" or pad.startswith(OP_HOOFDDOMEIN):
            return treffer.group(0)
        return f'{treffer.group(1)}{basis}{pad}"'

    return _LOKAAL_ADRES.sub(vervang, html)


def proxy_csp(csp: str, basis: str) -> str:
    """CSP voor een pagina via de proxy: 'self' is daar het hoofddomein, dus ook ``basis`` mag."""
    csp = csp.replace("report-uri /", f"report-uri {basis}/")
    return csp.replace("'self'", f"'self' {basis}")


def klaar_voor_proxy(request: HttpRequest, tenant: Tenant, response: HttpResponse) -> HttpResponse:
    """Maak een winkelpagina die via de proxy op het hoofddomein komt bruikbaar daar.

    Alleen bij een geldige proxy-header en een publiek domein; anders ongewijzigd. De CSP zet
    deze functie zelf, ``core.middleware.CSPMiddleware`` laat een al gezette CSP staan.
    """
    if not (publiek_domein(tenant) and via_proxy(request)):
        return response
    if response.streaming or not response.get("Content-Type", "").startswith("text/html"):
        return response
    basis = bestel_basis(tenant)
    response.content = maak_absoluut(response.content.decode(response.charset), basis).encode(
        response.charset
    )
    csp = str(getattr(settings, "CSP_HEADER", "") or "")
    if csp:
        response["Content-Security-Policy"] = proxy_csp(csp, basis)
    return response
