"""Publieke self-service ophaalpunt-checkout (ophaalpunt-QR, shop-host).

Twee views, gemount in ``shop/urls.py`` zodat ``request.tenant`` via de
``TenantRoutingMiddleware`` gezet is en de Mollie-webhook (``/api/payments/webhook/``)
op dezelfde host bereikbaar is:

- ``selfservice_pickup_page`` (GET): rendert de grab-and-go tap-lijst-pagina
  (de volledige Variant B-UI komt in COMMIT_5; hier de route + opt-in-gate).
- ``SelfServicePickupCatalogView`` (GET): de webshop-catalogus minus de categorieen die
  de bakker van het ophaalpunt weert (``hide_products_from_ophaalpunt``).
- ``selfservice_pickup_checkout`` (POST): valideert via ``SelfServiceOrderSerializer``,
  resolved de default-prijscategorie-slug en roept de gedeelde service
  ``start_counter_qr_payment`` (COMMIT_2) aan. Geeft de Mollie-``checkout_url``
  als JSON terug; de client (COMMIT_5) navigeert er zelf naartoe.

Fail-closed: staat ``selfservice_pickup_enabled`` uit, dan geven beide 404.
Alleen HTTP/binding - geen business-logica (die zit in de serializer + service).
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from django.db.models import QuerySet
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.translation import gettext
from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

from api.serializers.selfservice_order import SelfServiceOrderSerializer
from api.turnstile import turnstile_failed_body, verify_turnstile
from api.views.webshop_catalog import ProductListView
from core.logging import get_logger
from orders.services.counter_qr_payment import start_counter_qr_payment
from products.models import PriceCategory, Product
from shop.seo import build_meta_context

logger = get_logger(__name__)


class _CsrfExemptSessionAuth(SessionAuthentication):  # type: ignore[misc]
    """Session auth zonder CSRF voor publieke POST (zoals api/views/webshop_order.py)."""

    def enforce_csrf(self, request: Request) -> None:
        return


def selfservice_pickup_page(request: HttpRequest) -> HttpResponse:
    """GET de grab-and-go tap-lijst-pagina. Opt-in uit -> 404 (fail-closed)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if not getattr(tenant, "selfservice_pickup_enabled", False):
        raise Http404("Self-service ophaalpunt staat uit.")
    meta = build_meta_context(
        request=request, tenant=tenant, title_suffix="Ophaalpunt", noindex=True
    )
    # is_checkout_page onderdrukt de zwevende WhatsApp-knop (die viel over de
    # vaste Afrekenen-balk), net als op de webshop-checkout.
    return render(
        request,
        "webshop/selfservice_pickup.html",
        {**meta, "tenant": tenant, "is_checkout_page": True},
    )


class SelfServicePickupCatalogView(ProductListView):
    """GET de ophaalpunt-catalogus. Opt-in uit -> 404 (fail-closed).

    Zelfde lijst, prijzen en periode-regel als de webshop-catalogus (een anonieme klant
    ziet de default-categorie), maar met de ophaalpunt-zichtbaarheid: de categorie-
    schakelaar Ophaalpunt telt, Webshop niet (``visible_for_ophaalpunt``). De checkout-
    serializer weigert dezelfde set (getoond == bestelbaar).
    """

    permission_classes = [AllowAny]

    def get_queryset(self) -> QuerySet[Product]:
        tenant = self.request.tenant
        if not getattr(tenant, "selfservice_pickup_enabled", False):
            raise Http404("Self-service ophaalpunt staat uit.")
        return super().get_queryset()

    def _visible(self, qs: Any) -> Any:
        return qs.visible_for_ophaalpunt(self._parse_date())


@ratelimit(key="ip", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([_CsrfExemptSessionAuth])  # type: ignore[untyped-decorator]
@permission_classes([])  # type: ignore[untyped-decorator]
def selfservice_pickup_checkout(request: Any) -> Response:
    """POST een self-service ophaalpunt-bestelling -> Mollie-checkout-URL (JSON).

    Opt-in-gate (404), serializer-validatie, Turnstile, default-categorie-slug,
    service-aanroep. De client navigeert naar ``checkout_url`` (geen server-302:
    het is Mollie-server-data, dus ook geen host-sanitatie nodig).
    """
    tenant = request.tenant
    if not getattr(tenant, "selfservice_pickup_enabled", False):
        raise Http404("Self-service ophaalpunt staat uit.")

    serializer = SelfServiceOrderSerializer(data=request.data, context={"request": request})
    if not serializer.is_valid():
        raise DRFValidationError(serializer.errors)
    data = serializer.validated_data

    if not verify_turnstile(data.get("turnstile_token")):
        return Response(turnstile_failed_body(), status=http_status.HTTP_403_FORBIDDEN)

    # Getoonde == afgerekend: dezelfde default-categorie-resolutie als de catalogus
    # (api/views/webshop_catalog.py), NIET hardcoded "retail" (zie plan-Tripwire).
    default_cat = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    price_category_slug = default_cat.slug if default_cat else "retail"

    # Eigen, simpele bedankpagina voor de grab-and-go-verkoop (NIET de webshop-
    # bevestiging: die gaat over bezorging/afhaaldatum/account). De service plakt
    # /<tracking_token>/ achter deze basis -> /ophaalpunt/bedankt/<token>/.
    redirect_url = request.build_absolute_uri("/ophaalpunt/bedankt/")
    webhook_url = request.build_absolute_uri("/api/payments/webhook/")

    try:
        result = start_counter_qr_payment(
            tenant=tenant,
            lines=data["lines"],
            idempotency_key=data.get("idempotency_key") or uuid4(),
            redirect_url=redirect_url,
            webhook_url=webhook_url,
            receipt_email=data.get("receipt_email", ""),
            price_category_slug=price_category_slug,
        )
    except ValueError as exc:
        return Response({"error": str(exc)}, status=http_status.HTTP_400_BAD_REQUEST)
    except Exception:
        # Mollie-fout / ontbrekende config: fail-closed, geen afgeronde verkoop.
        logger.exception("selfservice_pickup_checkout_failed")
        return Response(
            {"error": gettext("Afrekenen kon niet gestart worden. Probeer het opnieuw.")},
            status=http_status.HTTP_502_BAD_GATEWAY,
        )

    return Response({"order_id": result.order.pk, "checkout_url": result.checkout_url})
