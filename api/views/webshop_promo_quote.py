"""POST /api/promo/quote/: wat een actiecode doet voor deze mand (docs/features/actiecodes.md).

Publiek en zonder side-effects; geen sessie-ingang. ``create_order`` toetst bij het
bestellen alles opnieuw. Onbekend, verlopen en uitgezet geven dezelfde uitkomst, en
de ratelimit remt raden.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.serializers.webshop_promo_quote import PromoQuoteSerializer
from api.views.webshop_dates import _resolve_account_and_category
from api.views.webshop_order import _CsrfExemptSessionAuth
from promotions.services.quote import quote_for_basket
from promotions.services.quote_basket import BasketLine


def _bedrag(waarde: Decimal | None) -> str | None:
    return None if waarde is None else f"{waarde:.2f}"


@ratelimit(key="ip", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([_CsrfExemptSessionAuth])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def promo_quote_view(request: Any) -> Response:
    """Status, meldtekst en cadeau voor de meegestuurde mand; 400 bij een ongeldige mand."""
    serializer = PromoQuoteSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    tenant = request.tenant
    account, price_category = _resolve_account_and_category(request, tenant)
    try:
        quote = quote_for_basket(
            tenant=tenant,
            code=data["code"],
            lines=[
                BasketLine(
                    product_id=line["product_id"],
                    quantity=line["quantity"],
                    option_ids=tuple(line["selected_option_ids"]),
                    has_custom_text=line["has_custom_text"],
                )
                for line in data["lines"]
            ],
            price_category=price_category,
            account=account,
            payment_method=data["payment_method"] or None,
        )
    except ValueError as exc:
        return Response({"error": str(exc)}, status=http_status.HTTP_400_BAD_REQUEST)
    return Response(
        {
            "status": quote.status,
            "message": quote.message,
            "code": quote.code,
            "product_id": quote.product_id,
            "product": quote.product_name,
            "quantity": quote.product_quantity,
            "image": quote.product_image,
            "normal_price": _bedrag(quote.normal_price_incl),
            "threshold": _bedrag(quote.threshold_incl),
            "shortfall": _bedrag(quote.shortfall_incl),
            "allows_post": quote.allows_post,
            "kind": quote.kind,
            "discount": _bedrag(quote.discount_incl),
            "discount_sats": quote.discount_sats,
            "applies": quote.applies,
        }
    )
