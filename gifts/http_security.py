"""Expliciete tenant/origin/CSRF- en proxygrenzen voor anonieme cadeauroutes.

De foutteksten gaan als JSON-`detail` naar de bezoeker en staan in de taal van de aanvraag
(49T048); NL woordelijk gelijk.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from ipaddress import ip_address, ip_network
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext
from rest_framework.exceptions import APIException, ParseError, PermissionDenied, Throttled

from core.middleware_csrf import VerifiedHostCsrfMiddleware
from core.models import Tenant
from gifts.models import GiftCampaign


@dataclass(frozen=True)
class PublicGiftBinding:
    tenant: Tenant
    campaign: GiftCampaign
    origins: frozenset[str]


def _valid_origin(origin: object) -> bool:
    if not isinstance(origin, str):
        return False
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    return bool(
        parsed.netloc
        and not parsed.username
        and not parsed.path
        and not parsed.query
        and not parsed.fragment
        and "*" not in origin
        and (parsed.scheme == "https" or (local and parsed.scheme == "http"))
    )


def bind_public_campaign(request: HttpRequest) -> PublicGiftBinding:
    tenant = getattr(request, "tenant", None)
    routes = getattr(settings, "GIFT_PUBLIC_CAMPAIGNS", {})
    route = routes.get(request.get_host()) if isinstance(routes, dict) else None
    if (
        not isinstance(tenant, Tenant)
        or not isinstance(route, dict)
        or route.get("tenant_id") != tenant.pk
    ):
        raise PermissionDenied(gettext("De cadeaucampagne is niet beschikbaar."))
    origins = route.get("origins")
    if (
        not isinstance(origins, list | tuple)
        or not origins
        or not all(_valid_origin(origin) for origin in origins)
    ):
        raise PermissionDenied(gettext("De cadeaucampagne is niet beschikbaar."))
    campaign_id = route.get("campaign_id")
    if type(campaign_id) is not int:
        raise PermissionDenied(gettext("De cadeaucampagne is niet beschikbaar."))
    campaign: GiftCampaign | None = (
        GiftCampaign.objects.filter(tenant=tenant, pk=campaign_id).select_related("product").first()
    )
    if campaign is None or campaign.product.tenant_id != tenant.pk:
        raise PermissionDenied(gettext("De cadeaucampagne is niet beschikbaar."))
    return PublicGiftBinding(tenant, campaign, frozenset(origins))


def personal_tenant(request: HttpRequest) -> Tenant:
    """Bestaande rechten blijven bereikbaar wanneer nieuwe uitgifte dichtgaat."""
    tenant = getattr(request, "tenant", None)
    if not isinstance(tenant, Tenant) or request.get_host() != tenant.get_shop_domain():
        raise PermissionDenied(gettext("Deze cadeaulink hoort niet bij deze winkel."))
    return tenant


class _GiftCsrfCheck(VerifiedHostCsrfMiddleware):
    def __init__(self, origins: frozenset[str]) -> None:
        super().__init__(lambda request: HttpResponse())
        self.origins = origins

    def _origin_verified(self, request: HttpRequest) -> bool:
        return request.META.get("HTTP_ORIGIN") in self.origins

    def _check_referer(self, request: HttpRequest) -> None:
        # Exacte referer-origin is al gecontroleerd in enforce_gift_csrf.
        return None

    def _reject(self, request: HttpRequest, reason: str) -> HttpResponse:
        return HttpResponse(status=403)


def enforce_gift_csrf(request: HttpRequest, origins: frozenset[str]) -> None:
    origin = request.META.get("HTTP_ORIGIN", "")
    if not origin:
        try:
            referer = urlsplit(request.META.get("HTTP_REFERER", ""))
        except ValueError:
            raise PermissionDenied(gettext("Ongeldige herkomst.")) from None
        origin = f"{referer.scheme}://{referer.netloc}"
    if origin not in origins:
        raise PermissionDenied(gettext("Open het formulier opnieuw vanuit deze website."))
    if len(request.body) > 8192:
        raise ParseError(gettext("Het formulier is te groot."))
    check = _GiftCsrfCheck(origins)
    request.csrf_processing_done = False  # type: ignore[attr-defined]
    check.process_request(request)
    if check.process_view(request, lambda request: HttpResponse(), (), {}) is not None:
        raise PermissionDenied(gettext("Open het formulier opnieuw en probeer het nog eens."))


def client_key(group: str, request: HttpRequest) -> str:
    """Alleen de expliciet toegestane gateway mag de bezoeker-IP doorgeven."""
    try:
        peer = ip_address(request.META.get("REMOTE_ADDR", ""))
        networks = getattr(settings, "GIFT_TRUSTED_PROXY_NETWORKS", ())
        trusted = any(peer in ip_network(network) for network in networks)
        forwarded = request.META.get("HTTP_X_GIFT_CLIENT_IP", "")
        if forwarded and not trusted:
            raise PermissionDenied(gettext("Onbetrouwbare verbindingsgegevens."))
        visitor = ip_address(forwarded) if trusted else peer
    except (ValueError, TypeError):
        raise PermissionDenied(gettext("Onbetrouwbare verbindingsgegevens.")) from None
    return f"{getattr(getattr(request, 'tenant', None), 'pk', 0)}:{visitor}"


def limit_mailbox(tenant: Tenant, action: str, identifier: str) -> None:
    digest = salted_hmac("gift-rate-v1", identifier.strip().lower()).hexdigest()
    key = f"gift-rate:{tenant.pk}:{action}:{digest}"
    if not cache.add(key, 1, timeout=60):
        try:
            count = cache.incr(key)
        except ValueError:
            cache.add(key, 1, timeout=60)
            count = 1
        if count > 3:
            raise Throttled(wait=60, detail=gettext("Probeer het over een minuut nog eens."))


def private_response(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store, private"
    # Alleen de origin, nooit tokenpad/query. no-referrer maakt native POST Origin=null.
    response["Referrer-Policy"] = "strict-origin"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def no_store(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> HttpResponse:
        try:
            response = view(*args, **kwargs)
        except APIException as exc:
            response = JsonResponse({"detail": str(exc.detail)}, status=exc.status_code)
        except DjangoPermissionDenied:
            response = JsonResponse({"detail": gettext("Probeer het later nog eens.")}, status=403)
        return private_response(response)

    return wrapped
