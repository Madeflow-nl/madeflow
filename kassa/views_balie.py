"""HTTP-laag van de balierekening: openen en teruggeven. Kern: services/balierekening.py."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, cast

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from core.mixins import role_required
from core.models import TenantStaff
from kassa.serializers_balie import BalieOpenSerializer, BalieTeruggeefSerializer
from kassa.serializers_korting import kassa_korting_uit
from kassa.services.balierekening import geef_terug, open_balierekening
from kassa.services.device_trust import toestel_van
from kassa.services.tafelplan import TableError, table_state
from orders.services.losse_bon import losse_bon_of_none

if TYPE_CHECKING:
    from django.http import HttpRequest


def _gevalideerd(request: HttpRequest, serializer_class: Any) -> dict[str, Any] | JsonResponse:
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)
    serializer = serializer_class(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    return dict(serializer.validated_data)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def balie_open(request: HttpRequest) -> JsonResponse:
    """Zet het mandje op een balierekening, zodat het in delen betaald kan worden."""
    tenant = request.tenant  # type: ignore[attr-defined]
    data = _gevalideerd(request, BalieOpenSerializer)
    if isinstance(data, JsonResponse):
        return data
    try:
        tafel = open_balierekening(
            tenant=tenant,
            actor=cast("Any", request.user),
            lines=data["lines"],
            idempotency_key=data["idempotency_key"],
            receipt_email=data["receipt_email"],
            losse_bon=losse_bon_of_none(tenant, data.get("extra_bij_order_id")),
            korting=kassa_korting_uit(data.get("korting")),
            toestel=toestel_van(request),
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    return JsonResponse({"tafel": table_state(tafel)})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def balie_teruggeven(request: HttpRequest) -> JsonResponse:
    """Geef het betaalde deel contant terug; de verkoop vervalt."""
    data = _gevalideerd(request, BalieTeruggeefSerializer)
    if isinstance(data, JsonResponse):
        return data
    try:
        terug = geef_terug(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=cast("Any", request.user),
            table_id=data["table_id"],
            bedrag=data["bedrag"],
            toestel=toestel_van(request),
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    return JsonResponse({"teruggegeven": str(terug)})
