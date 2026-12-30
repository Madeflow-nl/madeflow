"""Kassa-endpoints voor de cadeaubon: saldo opvragen en inwisselen op een rekening.

Alleen HTTP: de buitendeur is ``kassa.serializers_cadeaubon``, de logica zit in
``kassa.services.cadeaubon`` en ``vouchers.services.redemption``.
"""

from __future__ import annotations

import json
from typing import Any, cast
from uuid import uuid4

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from kassa.serializers_cadeaubon import (
    CadeaubonInwisselenSerializer,
    CadeaubonSaldoSerializer,
    CadeaubonVerkochtSerializer,
)
from kassa.services import printopdracht
from kassa.services.cadeaubon import (
    VoucherError,
    cadeaubon_saldo,
    kassaverkoop_met_bon,
    verkochte_bonnen,
    wissel_cadeaubon_in,
    wissel_cadeaubon_in_bij_afhalen,
)
from kassa.services.device_trust import toestel_van
from kassa.services.pickup import PickupSettleError
from kassa.services.tafelplan import TableError
from orders.services.order_status import InvalidTransitionError


def _payload(request: HttpRequest) -> dict[str, Any] | None:
    try:
        parsed = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def cadeaubon_saldo_api(request: HttpRequest) -> JsonResponse:
    """Saldo van een bon voor het kassascherm. Readonly; inwisselen toetst opnieuw."""
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)
    serializer = CadeaubonSaldoSerializer(data=payload)
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    try:
        saldo = cadeaubon_saldo(
            tenant=request.tenant,  # type: ignore[attr-defined]
            code=serializer.validated_data["code"],
            table_id=serializer.validated_data.get("table_id"),
            order_id=serializer.validated_data.get("order_id"),
        )
    except VoucherError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    return JsonResponse(saldo)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def cadeaubon_inwisselen_api(request: HttpRequest) -> JsonResponse:
    """Betaal (een deel van) een tafel of balierekening met een cadeaubon."""
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)
    serializer = CadeaubonInwisselenSerializer(data=payload)
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data
    try:
        if data.get("order_id") is not None:
            resultaat = wissel_cadeaubon_in_bij_afhalen(
                tenant=request.tenant,  # type: ignore[attr-defined]
                actor=cast("Any", request.user),
                order_id=data["order_id"],
                code=data["code"],
                amount=data.get("amount"),
            )
        else:
            resultaat = wissel_cadeaubon_in(
                tenant=request.tenant,  # type: ignore[attr-defined]
                actor=cast("Any", request.user),
                table_id=data["table_id"],
                code=data["code"],
                amount=data.get("amount"),
                toestel=toestel_van(request),
            )
    except (TableError, VoucherError, InvalidTransitionError, PickupSettleError) as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    return JsonResponse(resultaat)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def cadeaubon_verkocht_api(request: HttpRequest) -> JsonResponse:
    """De in een verkoop verkochte cadeaubonnen met hun code, voor het betaald-scherm."""
    serializer = CadeaubonVerkochtSerializer(data=request.GET)
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    bonnen = verkochte_bonnen(
        tenant=request.tenant,  # type: ignore[attr-defined]
        order_id=serializer.validated_data["order_id"],
        actor=cast("Any", request.user),
    )
    response = JsonResponse({"bonnen": bonnen})
    response["Cache-Control"] = "no-store"
    return response


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def cadeaubon_printen_api(request: HttpRequest) -> JsonResponse:
    """Knop "Cadeaubon opnieuw printen": de verkochte bonnen van een verkoop nog een keer."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)
    serializer = CadeaubonVerkochtSerializer(data=payload)
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    order = kassaverkoop_met_bon(tenant=tenant, order_id=serializer.validated_data["order_id"])
    if order is None:
        return JsonResponse({"detail": gettext("Bestelling niet gevonden.")}, status=404)
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="gift_voucher_reprinted",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
        request=request,
    )
    uitkomst = printopdracht.cadeaubonnen(
        tenant=tenant, order=order, sleutel=f"knop:{uuid4().hex}", apparaat=toestel_van(request)
    )
    return JsonResponse(
        {
            "opdrachten": len(uitkomst.jobs),
            "meldingen": [
                gettext("Geen printer voor %(soort)s") % {"soort": soort}
                for soort in uitkomst.zonder_printer
            ],
        }
    )
