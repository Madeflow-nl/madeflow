"""Publieke checkout-endpoints voor tijdsblokken.

- ``GET /api/checkout-config/slots/?location_id=X&date=Y`` -> beschikbaarheid per blok.
- ``POST /api/checkout-config/slot-hold/`` -> claim/extend van een Redis soft-hold.

Beide zijn publiek (klant is niet ingelogd in checkout): ``AllowAny`` + ``@ratelimit``
(CLAUDE.md). Tenant komt uit ``request.tenant`` (host-routing), nooit uit user-input,
zodat holds en queries tenant-gescoped blijven.
"""

from __future__ import annotations

from datetime import date as date_type

from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.axes_helpers import get_client_ip
from api.serializers.webshop_slots import (
    SlotAvailabilitySerializer,
    SlotHoldRequestSerializer,
)
from orders.models import PickupLocation
from orders.services.slot_availability import list_slots_for
from orders.services.slot_hold import claim_hold, extend_hold


def _session_key(request: Request) -> str:
    """Geef de sessie-key; maak de sessie aan als die er nog niet is."""
    if request.session.session_key is None:
        request.session.create()
    return str(request.session.session_key)


@ratelimit(key="ip", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def slot_availability_view(request: Request) -> Response:
    """Lijst beschikbare tijdsblokken voor (locatie, datum)."""
    tenant = request.tenant
    location_id = request.query_params.get("location_id")
    date_str = request.query_params.get("date")
    if not location_id or not date_str:
        return Response(
            {"detail": "location_id en date zijn verplicht."},
            status=http_status.HTTP_400_BAD_REQUEST,
        )
    try:
        date = date_type.fromisoformat(date_str)
    except ValueError:
        return Response({"detail": "Ongeldige datum."}, status=http_status.HTTP_400_BAD_REQUEST)
    location = PickupLocation.objects.for_tenant(tenant).filter(pk=location_id).first()
    if location is None:
        return Response({"detail": "Locatie niet gevonden."}, status=http_status.HTTP_404_NOT_FOUND)
    slots = list_slots_for(tenant, location, date)
    return Response(SlotAvailabilitySerializer(slots, many=True).data)


@ratelimit(key="ip", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def slot_hold_view(request: Request) -> Response:
    """Claim (of verleng) een soft-hold op een tijdsblok voor deze sessie."""
    tenant = request.tenant
    serializer = SlotHoldRequestSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=http_status.HTTP_400_BAD_REQUEST)
    data = serializer.validated_data
    location = PickupLocation.objects.for_tenant(tenant).filter(pk=data["location_id"]).first()
    if location is None:
        return Response({"detail": "Locatie niet gevonden."}, status=http_status.HTTP_404_NOT_FOUND)
    session_key = _session_key(request)
    # Bestaat er al een hold voor deze sessie -> verleng (heartbeat); anders claim.
    if not extend_hold(tenant, location, data["date"], data["slot_start"], session_key):
        claimed = claim_hold(
            tenant,
            location,
            data["date"],
            data["slot_start"],
            session_key,
            client_ip=get_client_ip(request),
        )
        if not claimed:
            # Zachte hold: de checkout leest dit niet en gaat gewoon door.
            return Response(
                {"detail": "Te veel tijdsblokken vastgehouden vanaf dit adres."},
                status=http_status.HTTP_429_TOO_MANY_REQUESTS,
            )
    return Response({"ok": True})
