"""Afmeldpagina nieuwsbrief: één klik, Nederlands; docs/features/afmelden-een-klik.md."""

from __future__ import annotations

from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from django_ratelimit.decorators import ratelimit
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.exceptions import ParseError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.request import Request

from core.services.host_urls import host_url
from customers.serializers_newsletter import (
    NewsletterOneClickSerializer,
    NewsletterUnsubscribeSerializer,
)
from customers.services.newsletter_links import (
    InvalidNewsletterLink,
    load_unsubscribe_email,
    resubscribe_from_token,
    unsubscribe_from_token,
)
from gifts.http_security import client_key, enforce_gift_csrf, no_store, personal_tenant

TEMPLATE = "webshop/gifts/newsletter_unsubscribe.html"


@no_store
@ensure_csrf_cookie
@ratelimit(key=client_key, rate="20/m", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET", "POST"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
@parser_classes([JSONParser, FormParser, MultiPartParser])  # type: ignore[untyped-decorator]
def newsletter_unsubscribe(request: Request, token: str) -> HttpResponse:
    """GET toont alleen; afmelden of weer aanmelden gebeurt uitsluitend met een POST.

    Een POST uit de pagina gaat door de CSRF-gate van de shop-host. Alleen de exacte
    RFC 8058-body `List-Unsubscribe=One-Click` mag zonder cookie: het token is het
    bewijs en de actie kan alleen (idempotent) afmelden.
    """
    tenant = personal_tenant(request._request)
    try:
        load_unsubscribe_email(tenant, token)
    except InvalidNewsletterLink:
        return render(request._request, TEMPLATE, {"state": "invalid"}, status=404)
    if request.method != "POST":
        return render(request._request, TEMPLATE, {"state": "start"})
    # Body eerst inlezen en begrenzen: daarna mogen request.data en de CSRF-gate allebei lezen.
    if len(request._request.body) > 8192:
        raise ParseError("Het formulier is te groot.")
    if NewsletterOneClickSerializer(data=request.data).is_valid():
        unsubscribe_from_token(tenant, token, requested=True, source="newsletter-one-click")
        return HttpResponse("Je bent afgemeld.", content_type="text/plain; charset=utf-8")
    enforce_gift_csrf(request._request, frozenset({host_url(tenant.get_shop_domain())}))
    serializer = NewsletterUnsubscribeSerializer(data=request.data)
    if not serializer.is_valid():
        return render(request._request, TEMPLATE, {"state": "start"}, status=400)
    if serializer.validated_data["action"] == "resubscribe":
        try:
            resubscribe_from_token(tenant, token, requested=True)
        except InvalidNewsletterLink:
            return render(request._request, TEMPLATE, {"state": "start"}, status=409)
        return render(request._request, TEMPLATE, {"state": "resubscribed"})
    unsubscribe_from_token(tenant, token, requested=True)
    return render(request._request, TEMPLATE, {"state": "done"})
