"""Kassa-view: cashier wijzigt de regels van een afhaal-order (COMMIT_3).

Eigen module (niet in het 517-regelige ``kassa/views.py``-god-file). Spiegelt
het ``pickup_upsell``-patroon: ``@login_required`` + ``@role_required(CASHIER)``
+ POST, input via DRF-serializer (ADR-0002, geen ``request.data.get()``), de
business-rules fail-closed in ``kassa.services.afhaal_edit``.

Cashier-gated via de rol (NIET ``IsOrderOwner``: de medewerker is niet de
eigenaar). Tenant-scope loopt via ``request.tenant`` in de service-wrapper.
"""

from __future__ import annotations

import json

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from core.mixins import role_required
from core.models import TenantStaff
from kassa.serializers import PickupEditLinesSerializer, PickupRefundSerializer
from kassa.services.afhaal_edit import (
    AfhaalEditError,
    record_pickup_cash_refund,
    update_pickup_order_lines,
)
from orders.services.order_edit import OrderEditNotAllowed


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pickup_edit_lines(request: HttpRequest) -> JsonResponse:
    """Wijzig de regels (aantal/verwijderen) van een klaarstaande afhaal-order.

    Input via ``PickupEditLinesSerializer``; de business-rules staan fail-closed
    in ``update_pickup_order_lines``. Staat-conflict (niet-bewerkbare order,
    onbekende order/regel) -> 409; ongeldige invoer uit de service -> 400. De
    respons levert ``new_total`` + ``openstaand_saldo`` + ``lines`` zodat de UI
    de kaart ververst (COMMIT_5); geld-afhandeling volgt in COMMIT_4.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = PickupEditLinesSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    try:
        result = update_pickup_order_lines(
            tenant=tenant,
            order_id=data["order_id"],
            lines=data["lines"],
            actor=request.user if request.user.is_authenticated else None,
        )
    except (AfhaalEditError, OrderEditNotAllowed) as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse(result)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pickup_refund(request: HttpRequest) -> JsonResponse:
    """Leg de contant-terug vast na een verlaging van een vooruitbetaalde order.

    Input via ``PickupRefundSerializer`` (cross-field: client-bedrag == server
    ``refund_due``). De business-rules staan fail-closed in
    ``record_pickup_cash_refund``: server-leidend saldo, idempotent, geen
    Mollie-call (contant uit de la). Staat-conflict -> 409, ongeldige invoer ->
    400. De respons levert het bijgewerkte saldo (``terug_saldo`` 0 na succes).
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = PickupRefundSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    try:
        result = record_pickup_cash_refund(
            tenant=tenant,
            order_id=data["order_id"],
            expected_refund=data["expected_refund"],
            idempotency_key=data["idempotency_key"],
            actor=request.user if request.user.is_authenticated else None,
        )
    except AfhaalEditError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse(result)
