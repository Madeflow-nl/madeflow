"""POST /api/herroepen/opzoeken/ en /bevestigen/: de twee stappen van de herroepknop.

Zie ``docs/features/herroeping.md`` (Toegang en remmen). Publiek: captcha en remmen
per IP, per e-mailadres en per bestelnummer op stap 1; stap 2 draait op de kortlevende
sleutel uit stap 1. Alleen binding en foutvertaling; de logica zit in
``orders.services.herroeping``.
"""

from __future__ import annotations

from typing import Any

from django.core.cache import cache
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext, gettext_noop
from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import Throttled
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.serializers.webshop_herroeping import (
    HerroepingBevestigenSerializer,
    HerroepingOpzoekenSerializer,
)
from api.turnstile import TURNSTILE_FAILED_CODE, verify_turnstile
from api.views.webshop_order import _CsrfExemptSessionAuth
from orders.services.bedenktijd import bedenktijd_open, herroepbare_regels
from orders.services.herroeping import (
    HerroepingGeweigerd,
    lees_sleutel,
    leg_herroeping_vast,
    maak_sleutel,
    ontvangen_tekst,
    weigerzin,
    zoek_order_voor_herroeping,
)

REM_PER_UUR = 5
TURNSTILE_HERROEPING = gettext_noop("De beveiligingscontrole lukte niet. Probeer het nog een keer.")


def _rem(tenant_pk: int, soort: str, waarde: str) -> None:
    """Hooguit 5 opzoekpogingen per uur per e-mailadres of bestelnummer (raden stoppen)."""
    # Zelfde normalisatie als het opzoeken (getrimd, zonder #, kleine letters): anders telt
    # "#BLU-1" los van "BLU-1".
    schoon = waarde.strip().lstrip("#").strip().lower()
    digest = salted_hmac("herroeping-rem-v1", schoon).hexdigest()
    sleutel = f"herroeping-rem:{tenant_pk}:{soort}:{digest}"
    if cache.add(sleutel, 1, timeout=3600):
        return
    try:
        aantal = cache.incr(sleutel)
    except ValueError:
        cache.add(sleutel, 1, timeout=3600)
        return
    if aantal > REM_PER_UUR:
        raise Throttled(
            wait=3600, detail=gettext("Te veel pogingen. Probeer het over een uur nog eens.")
        )


def _fout(tekst: str) -> Response:
    return Response({"error": tekst}, status=http_status.HTTP_400_BAD_REQUEST)


# 10 per uur per IP: een herkansing met een vers Turnstile-token kost een tweede request; de
# echte rem tegen raden is die per e-mailadres en per bestelnummer (5 per uur).
@ratelimit(key="ip", rate="10/h", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([_CsrfExemptSessionAuth])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def herroepen_opzoeken_view(request: Any) -> Response:
    """Stap 1: 200 met bestelnummer, besteldatum, herroepbare regels en sleutel; anders 400."""
    serializer = HerroepingOpzoekenSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    if not verify_turnstile(data["turnstile_token"]):
        # 403 met de code, zoals de checkout: TurnstileRetry.postJson probeert dan stil opnieuw.
        return Response(
            {"error": gettext(TURNSTILE_HERROEPING), "code": TURNSTILE_FAILED_CODE},
            status=http_status.HTTP_403_FORBIDDEN,
        )
    tenant = request.tenant
    _rem(tenant.pk, "email", data["email"])
    _rem(tenant.pk, "bestelnummer", data["bestelnummer"])
    try:
        order = zoek_order_voor_herroeping(
            tenant, email=data["email"], bestelnummer=data["bestelnummer"]
        )
    except HerroepingGeweigerd as exc:
        return _fout(str(exc))
    if not bedenktijd_open(order):
        return _fout(weigerzin(order))
    return Response(
        {
            "bestelnummer": order.order_number,
            "besteldatum": timezone.localtime(order.order_date).date().isoformat(),
            "regels": herroepbare_regels(tenant, order),
            "sleutel": maak_sleutel(tenant, order, naam=data["naam"], email=data["email"]),
        }
    )


@ratelimit(key="ip", rate="20/h", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([_CsrfExemptSessionAuth])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def herroepen_bevestigen_view(request: Any) -> Response:
    """Stap 2: 201 met het tijdstip van ontvangst zoals in de mail; anders 400 met een zin."""
    serializer = HerroepingBevestigenSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    tenant = request.tenant
    try:
        order, naam, email = lees_sleutel(tenant, data["sleutel"])
        herroeping = leg_herroeping_vast(
            tenant,
            order,
            naam=naam,
            email=email,
            regels=[(r["orderregel_id"], r["aantal"]) for r in data["regels"]],
            hele_bestelling=data["hele_bestelling"],
            toelichting=data["toelichting"],
        )
    except HerroepingGeweigerd as exc:
        return _fout(str(exc))
    return Response(
        {
            "bestelnummer": order.order_number,
            "ontvangen_op": ontvangen_tekst(herroeping),
            "voor_verzending": herroeping.voor_verzending,
            "retour": herroeping.retour_id is not None,
        },
        status=http_status.HTTP_201_CREATED,
    )
