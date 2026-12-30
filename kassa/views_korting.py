"""Kassa-endpoints voor de korting: code vooraf toetsen en korting op een afhaal-order.

Alleen HTTP: de buitendeur is ``KassaQuoteSerializer``, de logica zit in
``kassa.services.kassa_korting_quote``. Readonly, verbruikt niets; het afrekenen toetst opnieuw.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from core.mixins import role_required
from core.models import TenantStaff
from kassa.serializers_korting import (
    KassaQuoteSerializer,
    PickupKortingSerializer,
    kassa_korting_uit,
)
from kassa.services.afhaal_korting import AfhaalOnbekend, zet_korting_op_afhaalorder
from kassa.services.kassa_korting_quote import quote_kassa_code
from promotions.services.redemption import PromoError


def _bedrag(waarde: Decimal | None) -> str | None:
    return None if waarde is None else f"{waarde:.2f}"


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def korting_quote(request: HttpRequest) -> JsonResponse:
    """Status, tekst en bedrag van een actiecode voor dit kassamandje; 400 bij een vreemd mandje."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": "Ongeldige JSON."}, status=400)
    serializer = KassaQuoteSerializer(data=payload)
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data
    try:
        quote = quote_kassa_code(
            tenant,
            code=data["code"],
            lines=data["lines"],
            payment_method=data["payment_method"],
            email=data["email"],
            price_category_slug=data["price_category"],
            customer_id=data["customer_id"],
        )
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    return JsonResponse(
        {
            "status": quote.status,
            "message": quote.message,
            "code": quote.code,
            "kind": quote.kind,
            "product": quote.product_name,
            "discount": _bedrag(quote.discount_incl),
            "discount_sats": quote.discount_sats,
            "shortfall": _bedrag(quote.shortfall_incl),
            "applies": quote.applies,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pickup_korting(request: HttpRequest) -> JsonResponse:
    """Zet een korting of actiecode op een onbetaalde afhaal-order; geeft het nieuwe totaal."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": "Ongeldige JSON."}, status=400)
    serializer = PickupKortingSerializer(data=payload)
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data
    korting = kassa_korting_uit(data["korting"])
    assert korting is not None
    try:
        result = zet_korting_op_afhaalorder(
            tenant=tenant,
            order_id=data["order_id"],
            korting=korting,
            user=request.user if request.user.is_authenticated else None,
        )
    except AfhaalOnbekend as exc:
        return JsonResponse({"detail": str(exc)}, status=404)
    except (ValueError, PromoError) as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    return JsonResponse(result)
