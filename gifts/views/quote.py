"""Readonly cadeauquote voor de gewone webshopcheckout.

Geen mutatie en geen sessie. De uitkomst noemt het cadeaubrood (naam en foto),
regelbedragen, totaal, vervaldatum en een mandjevingerafdruk. Persoonsgegevens
(``contact``: e-mailadres en voornaam van het recht) alleen bij een checkouttoken uit
de persoonlijke mail, nooit bij een ingetikte code; de browser zet ze alleen in de
formuliervelden.
Definitief bestellen rekent en toetst opnieuw; een oude quote geeft geen prijsrecht.
"""

from __future__ import annotations

from django.http import HttpResponse, JsonResponse
from django_ratelimit.decorators import ratelimit
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    parser_classes,
    permission_classes,
)
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.request import Request

from accounts.utils import get_customer_account
from gifts.http_security import client_key, no_store, personal_tenant
from gifts.serializers.quote import GiftQuoteSerializer
from gifts.services.checkout import gift_credential_from, order_line_inputs
from gifts.services.links import last_order_day
from gifts.services.quote import GiftQuoteError, build_gift_quote
from orders.services.webshop_checkout import (
    CheckoutValidationError,
    resolve_checkout_price_context,
)


@no_store
@ratelimit(key=client_key, rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
@parser_classes([JSONParser])  # type: ignore[untyped-decorator]
def quote(request: Request) -> HttpResponse:
    tenant = personal_tenant(request._request)
    serializer = GiftQuoteSerializer(data=request.data, context={"request": request._request})
    if not serializer.is_valid():
        raise ValidationError(serializer.errors)
    data = serializer.validated_data
    account = get_customer_account(request._request)
    if account is not None and account.tenant_id != tenant.pk:
        account = None
    try:
        price_category, _slug, _location = resolve_checkout_price_context(
            tenant=tenant, account=account, pickup_location_id=data["pickup_location_id"]
        )
        result = build_gift_quote(
            tenant=tenant,
            credential=gift_credential_from(data),
            lines=order_line_inputs(data),
            fulfilment_type=data["fulfilment_type"],
            price_category=price_category,
            account=account,
        )
    except GiftQuoteError as exc:
        return JsonResponse({"detail": exc.message, "reason": exc.reason}, status=400)
    except CheckoutValidationError as exc:
        return JsonResponse({"detail": exc.message, "reason": "location"}, status=exc.status)
    body: dict[str, object] = {
        "product": result.product_name,
        "image": result.product_image,
        "valid_until": last_order_day(result.expires_at).isoformat(),
        "lines": [
            {
                "product_id": line.product_id,
                "name": line.name,
                "quantity": line.quantity,
                "total": str(line.total_incl),
                "is_gift": line.is_gift,
            }
            for line in result.lines
        ],
        "total": str(result.total),
        "fingerprint": result.fingerprint,
    }
    if result.contact is not None:
        body["contact"] = {
            "email": result.contact.email,
            "first_name": result.contact.first_name,
        }
    return JsonResponse(body)
