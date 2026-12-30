from __future__ import annotations

from typing import Any
from uuid import uuid4

from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.csrf import ensure_csrf_cookie
from django_ratelimit.decorators import ratelimit
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.request import Request

from core.logging import get_logger
from gifts.http_security import (
    bind_public_campaign,
    client_key,
    enforce_gift_csrf,
    limit_mailbox,
    no_store,
    private_response,
)
from gifts.serializers.signup import GiftResendSerializer, GiftSignupSerializer
from gifts.services.signup import newsletter_text, request_gift_resend, request_gift_signup

logger = get_logger(__name__)


@no_store
@ratelimit(key=client_key, rate="60/m", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def config(request: Request) -> HttpResponse:
    binding = bind_public_campaign(request._request)
    now = timezone.now()
    return private_response(
        JsonResponse(
            {
                "active": binding.campaign.is_active
                and binding.campaign.starts_at <= now < binding.campaign.ends_at,
                "product": binding.campaign.product.name,
                "validity_days": 90,
                "newsletter_text": newsletter_text(binding.tenant),
                "form_url": "/cadeau/",
            }
        )
    )


@no_store
@ensure_csrf_cookie
@ratelimit(key=client_key, rate="60/m", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def csrf(request: Request) -> HttpResponse:
    bind_public_campaign(request._request)
    return private_response(JsonResponse({"csrf_token": get_token(request._request)}))


@no_store
@ensure_csrf_cookie
@ratelimit(key=client_key, rate="20/m", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET", "POST"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
@parser_classes([JSONParser, FormParser])  # type: ignore[untyped-decorator]
def signup(request: Request, *, json_only: bool = False) -> HttpResponse:
    binding = bind_public_campaign(request._request)
    context: dict[str, Any] = {
        "campaign": binding.campaign,
        "newsletter_text": newsletter_text(binding.tenant),
    }
    if request.method == "POST":
        enforce_gift_csrf(request._request, binding.origins)
        serializer = GiftSignupSerializer(data=request.data)
        if not serializer.is_valid():
            context.update(form_data=serializer.initial_data, errors=serializer.errors)
            return _response(request, context, json_only, 400)
        data = serializer.validated_data
        limit_mailbox(binding.tenant, "signup", data["email"])
        try:
            result = request_gift_signup(binding.tenant, binding.campaign.pk, **data)
        except Exception as exc:
            # Geen invoer, capability of exceptiontekst in de publieke storingstekst.
            logger.error(
                "gift_signup_unavailable", tenant_id=binding.tenant.pk, failure=type(exc).__name__
            )
            context.update(
                form_data=data,
                message=gettext(
                    "Het lukt nu even niet. Je invoer blijft staan; probeer het later nog eens."
                ),
            )
            return _response(request, context, json_only, 503)
        context.update(result.public_response)
    return _response(request, context, json_only, 200)


def _response(
    request: Request, context: dict[str, Any], json_only: bool, status: int
) -> HttpResponse:
    if json_only:
        public = {key: context[key] for key in ("message", "errors") if key in context}
        return private_response(JsonResponse(public, status=status))
    return private_response(
        render(request._request, "webshop/gifts/signup.html", context, status=status)
    )


@no_store
@ensure_csrf_cookie
@ratelimit(key=client_key, rate="10/m", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET", "POST"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
@parser_classes([JSONParser, FormParser])  # type: ignore[untyped-decorator]
def resend(request: Request) -> HttpResponse:
    binding = bind_public_campaign(request._request)
    context: dict[str, Any] = {"resend": True, "request_id": uuid4()}
    if request.method == "POST":
        enforce_gift_csrf(request._request, binding.origins)
        serializer = GiftResendSerializer(data=request.data)
        if not serializer.is_valid():
            context.update(form_data=serializer.initial_data, errors=serializer.errors)
            return private_response(
                render(request._request, "webshop/gifts/signup.html", context, status=400)
            )
        data = serializer.validated_data
        limit_mailbox(binding.tenant, "resend", data["email"])
        result = request_gift_resend(binding.tenant, binding.campaign.pk, **data)
        context.update(result.public_response)
    return private_response(render(request._request, "webshop/gifts/signup.html", context))
