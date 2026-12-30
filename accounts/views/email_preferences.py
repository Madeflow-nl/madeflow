"""Publieke, geharde afmeld-bevestigpagina op het Customer-token (per mailsoort).

GET toont alleen de bevestigpagina (mail-scanners die de link prefetchen mogen
NIET afmelden); de mutatie gebeurt uitsluitend via POST. Elke faalreden toont
dezelfde neutrale pagina (geen info-lek over welke tokens bestaan), patroon van
``demo_auto_login`` in ``tokens.py``.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django_ratelimit.decorators import ratelimit
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.forms import UnsubscribeConfirmForm
from accounts.serializers import EmailVoorkeurenSerializer
from accounts.services.email_preferences import (
    SOORT_LABELS,
    UnsubscribeNotPossible,
    unsubscribe,
    update_email_preferences,
)
from accounts.utils import get_customer_account
from customers.models import Customer

if TYPE_CHECKING:
    from core.models import Tenant

_TEMPLATE = "shop/account/mail_afmelden.html"


def _neutral(request: HttpRequest) -> HttpResponse:
    """Eén neutrale pagina voor élke faalreden (geen info-lek welke tokens bestaan)."""
    return render(request, _TEMPLATE, {"state": "invalid"}, status=400)


def _customer_for_token(token: str, tenant: Tenant | None) -> Customer | None:
    """Tenant-scoped token-lookup; None bij ongeldig formaat of geen match."""
    if tenant is None:
        return None
    try:
        token_uuid = uuid.UUID(token)
    except (ValueError, AttributeError, TypeError):
        return None
    try:
        return Customer.objects.get(email_pref_token=token_uuid, tenant=tenant)
    except Customer.DoesNotExist:
        return None


@ratelimit(key="ip", rate="30/m", block=True)  # type: ignore[untyped-decorator]
def mail_unsubscribe(request: HttpRequest, token: str, soort: str) -> HttpResponse:
    """GET toont de bevestigpagina (muteert niets); POST voert de afmelding uit."""
    tenant: Tenant | None = getattr(request, "tenant", None)
    customer = _customer_for_token(token, tenant)
    label = SOORT_LABELS.get(soort)
    if customer is None or label is None:
        return _neutral(request)

    if request.method == "POST":
        form = UnsubscribeConfirmForm({"soort": soort})
        if not form.is_valid():
            return _neutral(request)
        try:
            unsubscribe(customer, form.cleaned_data["soort"])
        except UnsubscribeNotPossible:
            return _neutral(request)
        return render(request, _TEMPLATE, {"state": "done", "label": label})

    return render(request, _TEMPLATE, {"state": "confirm", "label": label, "soort": soort})


@api_view(["POST"])  # type: ignore[untyped-decorator]
@permission_classes([IsAuthenticated])  # type: ignore[untyped-decorator]
def email_preferences_update(request: Request) -> Response:
    """Sla de drie e-mailvoorkeuren op vanaf de instellingen-pagina.

    IsAuthenticated (sessie-klant). Scope't expliciet op het eigen account binnen
    de huidige tenant; een ingelogde gebruiker zonder klant-account of op een
    andere tenant krijgt 403.
    """
    account = get_customer_account(request)
    tenant = getattr(request, "tenant", None)
    if account is None or tenant is None or account.tenant_id != tenant.pk:
        return Response({"error": "Geen klant-account voor deze gebruiker."}, status=403)

    serializer = EmailVoorkeurenSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    update_email_preferences(account, **serializer.validated_data)
    return Response({"ok": True})
